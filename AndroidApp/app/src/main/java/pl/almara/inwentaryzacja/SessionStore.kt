package pl.almara.inwentaryzacja

import android.content.Context
import android.database.DatabaseUtils
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import org.json.JSONObject
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.UUID

object SessionStore {
    enum class AddResult { ADDED, DUPLICATE }

    private val stores = mutableMapOf<String, SQLiteOpenHelper>()

    fun timestamp(): String = SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.getDefault()).format(Date())

    private fun directory(context: Context) = File(context.filesDir, "sessions").apply { mkdirs() }

    private fun database(context: Context): SQLiteDatabase {
        val directory = directory(context)
        val path = File(directory, "inventory.sqlite").absolutePath
        return stores.getOrPut(path) {
            object : SQLiteOpenHelper(context.applicationContext, path, null, 1) {
                override fun onConfigure(db: SQLiteDatabase) {
                    db.setForeignKeyConstraintsEnabled(true)
                    db.execSQL("PRAGMA synchronous=FULL")
                }
                override fun onCreate(db: SQLiteDatabase) {
                    db.execSQL("CREATE TABLE sessions (id TEXT PRIMARY KEY, name TEXT NOT NULL, name_key TEXT NOT NULL, created_at TEXT NOT NULL, type TEXT NOT NULL)")
                    db.execSQL("CREATE INDEX session_names ON sessions(name_key)")
                    db.execSQL("CREATE TABLE scans (session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE, item_key TEXT NOT NULL, source_key TEXT NOT NULL, item TEXT NOT NULL)")
                    db.execSQL("CREATE INDEX scan_keys ON scans(session_id, item_key)")
                    db.execSQL("CREATE INDEX scan_sources ON scans(session_id, source_key)")
                }
                override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) = Unit
            }.apply { setWriteAheadLoggingEnabled(true) }.also { helper ->
                try { migrate(helper.writableDatabase, directory) }
                catch (error: Exception) { helper.close(); throw error }
            }
        }.writableDatabase
    }

    private fun migrate(db: SQLiteDatabase, directory: File) {
        for (file in JsonFiles.list(directory)) {
            val session = JsonFiles.read(file) { json ->
                Session(json.getString("id"), json.getString("name"), json.getString("createdAt"),
                    json.optString("type", Session.TYPE_PRODUCT), json.getJSONArray("items").let { items ->
                        (0 until items.length()).map { ItemJson.fromJson(items.getJSONObject(it)) }.toMutableList()
                    })
            } ?: continue
            db.beginTransaction()
            try {
                if (!exists(db, session.id)) {
                    insertSession(db, session)
                    db.compileStatement("INSERT INTO scans VALUES (?, ?, ?, ?)").use { insert ->
                        for (item in session.items) {
                            insert.bindString(1, session.id)
                            insert.bindString(2, item.inventoryRowId ?: item.key)
                            insert.bindString(3, item.selectionKey)
                            insert.bindString(4, ItemJson.toJson(item).toString())
                            insert.executeInsert()
                        }
                    }
                }
                db.setTransactionSuccessful()
            } finally { db.endTransaction() }
            JsonFiles.delete(file)
        }
    }

    private fun exists(db: SQLiteDatabase, id: String) =
        DatabaseUtils.longForQuery(db, "SELECT EXISTS(SELECT 1 FROM sessions WHERE id=?)", arrayOf(id)) != 0L

    private fun nameKey(name: String) = name.trim().replace(Regex("\\s+"), " ").lowercase(Locale.ROOT)

    private fun insertSession(db: SQLiteDatabase, session: Session) = db.execSQL(
        "INSERT INTO sessions VALUES (?, ?, ?, ?, ?)",
        arrayOf(session.id, session.name, nameKey(session.name), session.createdAt, session.type))

    private fun read(db: SQLiteDatabase, id: String): Session? = db.rawQuery(
        "SELECT name,created_at,type FROM sessions WHERE id=?", arrayOf(id)).use { row ->
        if (!row.moveToFirst()) return null
        val items = db.rawQuery("SELECT item FROM scans WHERE session_id=? ORDER BY rowid", arrayOf(id)).use { scans ->
            buildList { while (scans.moveToNext()) add(ItemJson.fromJson(JSONObject(scans.getString(0)))) }
        }
        Session(id, row.getString(0), row.getString(1), row.getString(2), items.toMutableList())
    }

    @Synchronized
    fun listSessions(context: Context): List<Session> {
        val db = database(context)
        return db.rawQuery("SELECT id FROM sessions ORDER BY created_at DESC", null).use { rows ->
            buildList { while (rows.moveToNext()) read(db, rows.getString(0))?.let { add(it) } }
        }
    }

    @Synchronized
    fun getSession(context: Context, id: String): Session? = read(database(context), id)

    @Synchronized
    fun createSession(context: Context, name: String, type: String = Session.TYPE_PRODUCT): Session? {
        val db = database(context)
        val normalized = name.trim().replace(Regex("\\s+"), " ")
        if (DatabaseUtils.longForQuery(db, "SELECT EXISTS(SELECT 1 FROM sessions WHERE name_key=?)", arrayOf(nameKey(normalized))) != 0L) return null
        return Session(UUID.randomUUID().toString(), normalized, timestamp(), type, mutableListOf()).also { insertSession(db, it) }
    }

    @Synchronized
    fun deleteSession(context: Context, id: String) { database(context).delete("sessions", "id=?", arrayOf(id)) }

    fun addItem(context: Context, sessionId: String, item: ScanItem): AddResult? =
        addItems(context, sessionId, listOf(item))?.let { if (it == 0) AddResult.DUPLICATE else AddResult.ADDED }

    @Synchronized
    fun addItems(context: Context, sessionId: String, items: List<ScanItem>): Int? {
        val db = database(context)
        db.beginTransaction()
        try {
            if (!exists(db, sessionId)) return null
            var added = 0
            db.compileStatement("INSERT INTO scans VALUES (?, ?, ?, ?)").use { insert ->
                for (item in items) {
                    val storedKey = item.inventoryRowId ?: item.key
                    val duplicate = DatabaseUtils.longForQuery(db,
                        "SELECT EXISTS(SELECT 1 FROM scans WHERE session_id=? AND item_key=?)", arrayOf(sessionId, storedKey)) != 0L
                    if (duplicate) continue
                    insert.bindString(1, sessionId)
                    insert.bindString(2, storedKey)
                    insert.bindString(3, item.selectionKey)
                    insert.bindString(4, ItemJson.toJson(item).toString())
                    insert.executeInsert()
                    added++
                }
            }
            db.setTransactionSuccessful()
            return added
        } finally { db.endTransaction() }
    }

    @Synchronized
    fun deleteItems(context: Context, sessionId: String, selected: Set<String>) {
        val db = database(context)
        db.beginTransaction()
        try {
            db.compileStatement("DELETE FROM scans WHERE session_id=? AND source_key=?").use { delete ->
                for (key in selected) {
                    delete.bindString(1, sessionId)
                    delete.bindString(2, key)
                    delete.executeUpdateDelete()
                }
            }
            db.setTransactionSuccessful()
        } finally { db.endTransaction() }
    }

    @Synchronized
    internal fun close(context: Context) { stores.remove(File(directory(context), "inventory.sqlite").absolutePath)?.close() }
}
