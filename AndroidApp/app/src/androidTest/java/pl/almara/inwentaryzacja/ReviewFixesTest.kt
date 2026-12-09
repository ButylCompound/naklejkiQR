package pl.almara.inwentaryzacja

import android.content.Context
import android.content.ContextWrapper
import android.content.pm.ApplicationInfo
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.json.JSONArray
import org.json.JSONException
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import java.io.File
import java.time.LocalDate
import java.util.UUID

@RunWith(AndroidJUnit4::class)
class ReviewFixesTest {
    private val base = InstrumentationRegistry.getInstrumentation().targetContext
    private val root = File(base.cacheDir, "review-fixes/" + UUID.randomUUID()).apply { mkdirs() }
    private val preferences = mutableSetOf<String>()
    private val context = object : ContextWrapper(base) {
        override fun getFilesDir() = File(root, "files").apply { mkdirs() }
        override fun getNoBackupFilesDir() = File(root, "no-backup").apply { mkdirs() }
        override fun getSharedPreferences(name: String, mode: Int): android.content.SharedPreferences {
            val key = root.name + name
            preferences.add(key)
            return base.getSharedPreferences(key, mode)
        }
    }
    @After fun close() {
        SessionStore.close(context)
        preferences.forEach { base.deleteSharedPreferences(it) }
        root.deleteRecursively()
    }

    private fun complete(): PzDocument {
        val doc = PzStore.create(context)
        PzStore.edit(context, doc.id) { it.copy(supplier = "Dostawca", receiver = "Jan", deliveryMatches = true) }
        repeat(2) { index -> PzStore.putEntry(context, doc.id, PzEntry(UUID.randomUUID().toString(), null, "PA 6", "LOT$index", "",
            "25.5".toBigDecimal(), "kg", PzCondition.OK, "", PzSummary.now())) }
        return PzStore.get(context, doc.id)!!
    }
    private fun scan(name: String = "Material", lot: String = "") = QrParser.parse(
        "$name | 25 kg | 2026-11-10 08:00 | JK | abcdefgh" + if (lot.isEmpty()) "" else " | $lot", "now")!!

    @Test fun malformedJsonAndValidJsonWithWrongFieldsDoNotBreakStores() {
        val good = complete()
        val corrupt = File(context.filesDir, "pz/" + UUID.randomUUID() + ".json")
        corrupt.writeText("{truncated")
        File(context.filesDir, "pz/" + UUID.randomUUID() + ".json").writeText("{}")
        JsonFiles.write(File(context.filesDir, "pz/" + UUID.randomUUID() + ".json"),
            PzJson.document(good.copy(id = UUID.randomUUID().toString(), createdAt = "invalid")))
        assertEquals(listOf(good), PzStore.list(context))
        assertTrue(corrupt.exists())
        File(context.filesDir, "material-catalog.json").writeText("{}")
        assertNull(CatalogStore.reload(context))
        File(context.filesDir, "label-rules.json").writeText("{truncated")
        assertTrue(LabelRuleStore.reload(context).updatedAt.isNotBlank())
        File(context.filesDir, "label-rules.json").writeText("{}")
        assertTrue(LabelRuleStore.reload(context).updatedAt.isNotBlank())
        val id = UUID.randomUUID().toString()
        Settings.setServerUrls(context, "http://server")
        File(context.filesDir, "pz_backup").mkdirs()
        File(context.filesDir, "pz_backup/$id.json").writeText("{")
        assertFalse(PzBackupStore.isBackedUp(context, id))
        File(context.noBackupFilesDir, "document-numbering.json").writeText("{}")
        assertNull(DocumentNumbering.identity(context).phoneNumber)
    }

    @Test fun pzNumbersContinuePastLocalHistoryAfterMissingAndCorruptNumberingState() {
        val year = LocalDate.now().year
        val old = PzStore.approve(context, complete().id)
        JsonFiles.write(File(context.filesDir, "pz/" + old.id + ".json"),
            PzJson.document(old.copy(number = "PZ/$year/03/0042", phoneNumber = 3)))
        val previousYear = old.copy(id = UUID.randomUUID().toString(), number = "PZ/${year - 1}/03/9999")
        JsonFiles.write(File(context.filesDir, "pz/" + previousYear.id + ".json"), PzJson.document(previousYear))
        JsonFiles.delete(File(context.noBackupFilesDir, "document-numbering.json"))
        assertEquals("PZ/$year/00/0043", PzStore.approve(context, complete().id).number)
        File(context.noBackupFilesDir, "document-numbering.json").writeText("{broken")
        assertEquals("PZ/$year/00/0044", PzStore.approve(context, complete().id).number)
    }

    @Test fun pzRecoveryAcceptsEquivalentAmountsAndOrderingButRejectsChangedData() {
        val original = PzStore.approve(context, complete().id)
        val file = File(context.filesDir, "pz/" + original.id + ".json")
        val saved = file.readBytes()
        val pdf = PzPdf.build(context, original).readBytes()
        val equivalent = original.copy(items = original.items.reversed().map { it.copy(
            quantity = it.quantity.setScale(4), sourceCode = "", barcodeFormat = "", materialId = "") })
        PzStore.restore(context, equivalent, pdf)
        assertEquals(original, PzStore.get(context, original.id))
        assertArrayEquals(saved, file.readBytes())
        val changed = equivalent.copy(items = equivalent.items.map { it.copy(quantity = "26".toBigDecimal()) })
        assertThrows(IllegalArgumentException::class.java) { PzStore.restore(context, changed, pdf) }
        assertArrayEquals(saved, file.readBytes())
    }

    @Test fun legacyInventoryMigratesWithoutDroppingRowsOrChangingCsvAndNamesStayUnique() {
        val first = scan()
        val items = mutableListOf(first, first.copy(labelId = "00000001"), scan(lot = "OTHER"))
        val old = Session(UUID.randomUUID().toString(), "Sesja Łódź", "2026-11-10 08:00:00", Session.TYPE_RAW, items)
        val file = File(context.filesDir, "sessions/" + old.id + ".json")
        JsonFiles.write(file, JSONObject().put("id", old.id).put("name", old.name).put("createdAt", old.createdAt)
            .put("type", old.type).put("items", JSONArray().apply { items.forEach { put(ItemJson.toJson(it)) } }))
        val corrupt = File(file.parentFile, UUID.randomUUID().toString() + ".json").apply { writeText("{") }
        assertEquals(old, SessionStore.getSession(context, old.id))
        assertFalse(file.exists())
        assertTrue(corrupt.exists())
        assertEquals(CsvExporter.buildCsv(old), CsvExporter.buildCsv(SessionStore.getSession(context, old.id)!!))
        assertNull(SessionStore.createSession(context, "  SESJA   ŁÓDŹ  "))
        assertEquals(SessionStore.AddResult.DUPLICATE, SessionStore.addItem(context, old.id, first.copy(labelId = "00000002")))
        SessionStore.close(context)
        assertEquals(old, SessionStore.getSession(context, old.id))
        SessionStore.deleteSession(context, old.id)
        SessionStore.close(context)
        assertNull(SessionStore.getSession(context, old.id))
    }

    @Test fun inventoryBatchFailureRollsBackAndRowsAppendAcrossReopens() {
        val session = SessionStore.createSession(context, "Append test")!!
        assertThrows(JSONException::class.java) {
            SessionStore.addItems(context, session.id, listOf(scan(), scan("Invalid").copy(quantity = Double.NaN)))
        }
        assertTrue(SessionStore.getSession(context, session.id)!!.items.isEmpty())
        assertEquals(1000, SessionStore.addItems(context, session.id, (1..1000).map { scan("Material $it") }))
        assertEquals(SessionStore.AddResult.ADDED, SessionStore.addItem(context, session.id, scan()))
        assertEquals(SessionStore.AddResult.DUPLICATE, SessionStore.addItem(context, session.id, scan().copy(labelId = "00000001")))
        assertEquals(SessionStore.AddResult.ADDED, SessionStore.addItem(context, session.id, scan(lot = "SECOND")))
        SessionStore.deleteItems(context, session.id, setOf(scan().sourceKey))
        SessionStore.close(context)
        val saved = SessionStore.getSession(context, session.id)!!
        assertEquals(1001, saved.items.size)
        assertEquals("SECOND", saved.items.last().lot)
        assertTrue(saved.items.none { it.key == scan().key })
    }

    @Test fun inventoryPreservesPrintedNumbersAndDeletesCountedPalletsIndividually() {
        val session = SessionStore.createSession(context, "Pallet labels", Session.TYPE_RAW)!!
        val raw = "PA 6 (7) | 25 kg | 2026-11-10 08:00 | JK | abcdefgh | LOT1"
        val item = QrParser.parse(raw, "now")!!.copy(raw = raw)
        assertEquals(3, SessionStore.addItems(context, session.id, PalletExpansion.expand(item, 3)))
        assertEquals(2, SessionStore.addItems(context, session.id, PalletExpansion.expand(item, 2)))
        SessionStore.close(context)

        val saved = SessionStore.getSession(context, session.id)!!
        assertEquals(List(5) { raw }, saved.items.map { it.raw })
        assertEquals(5, saved.items.map { it.selectionKey }.toSet().size)
        val selected = saved.items[1]
        SessionStore.deleteItems(context, session.id, setOf(selected.selectionKey))
        val remaining = SessionStore.getSession(context, session.id)!!
        assertEquals(saved.items - selected, remaining.items)
        val rows = CsvExporter.buildCsv(remaining).lines()
        assertEquals(List(4) { "PA 6 (7)" }, rows.slice(1..4).map { it.split(';')[2] })
        assertTrue(rows.contains("Łączna ilość (kg);100"))
    }

    @Test fun catalogueAndRulesStayParsedUntilReloadOrReplacement() {
        val catalogue = MaterialCatalog(PzSummary.now(), listOf(CatalogMaterial("1", "PIB32")))
        CatalogStore.replace(context, catalogue)
        repeat(20) { assertSame(catalogue, CatalogStore.get(context)) }
        File(context.filesDir, "material-catalog.json").writeText("{}")
        assertSame(catalogue, CatalogStore.get(context))
        assertNull(CatalogStore.reload(context))
        val rules = LabelRuleStore.get(context)
        repeat(20) { assertSame(rules, LabelRuleStore.get(context)) }
        JsonFiles.write(File(context.filesDir, "label-rules.json"), JSONObject(rules.json.toString()).put("updatedAt", "2026-11-10T12:00:00Z"))
        assertSame(rules, LabelRuleStore.get(context))
        val refreshed = LabelRuleStore.reload(context)
        assertEquals("2026-11-10T12:00:00Z", refreshed.updatedAt)
        assertNotSame(rules, refreshed)
        assertSame(refreshed, LabelRuleStore.get(context))
    }

    @Test fun alleyBoundsApplyToNewAndExistingSettings() {
        Settings.setAlleyCount(context, Int.MAX_VALUE)
        assertEquals(999, Settings.alleyCount(context))
        Settings.setAlleyCount(context, -5)
        assertEquals(1, Settings.alleyCount(context))
        context.getSharedPreferences("settings", Context.MODE_PRIVATE).edit().putInt("alley_count", 1000000).commit()
        assertEquals(999, Settings.alleyCount(context))
    }

    @Test fun finalizedRwPdfIsCachedAndAtomicBackupIsRecovered() {
        val doc = RwDocument(UUID.randomUUID().toString(), "RW/2026/03/0001", "2026-11-10 08:00:00", "Jan", "Ewa", mutableListOf(scan()))
        val file = RwPdf.build(context, doc)
        assertTrue(file.absolutePath.startsWith(File(context.filesDir, "rw_pdf").absolutePath))
        val bytes = file.readBytes()
        assertTrue(file.setLastModified(1000))
        assertEquals(file, RwPdf.build(context, doc))
        assertEquals(1000L, file.lastModified())
        assertArrayEquals(bytes, file.readBytes())
        assertTrue(file.renameTo(File(file.path + ".bak")))
        assertArrayEquals(bytes, RwPdf.build(context, doc).readBytes())
        assertThrows(IllegalStateException::class.java) { RwPdf.build(context, doc.copy(number = "")) }
    }

    @Test fun androidBackupAndTransferExcludeAllAppStorage() {
        assertEquals(0, base.applicationInfo.flags and ApplicationInfo.FLAG_ALLOW_BACKUP)
        for (resource in listOf(R.xml.backup_exclusions, R.xml.data_extraction_rules)) {
            base.resources.getXml(resource).use { xml ->
                var exclusions = 0
                while (xml.eventType != org.xmlpull.v1.XmlPullParser.END_DOCUMENT) {
                    if (xml.eventType == org.xmlpull.v1.XmlPullParser.START_TAG && xml.name == "exclude") {
                        assertEquals(".", xml.getAttributeValue(null, "path"))
                        exclusions++
                    }
                    xml.next()
                }
                assertEquals(if (resource == R.xml.backup_exclusions) 9 else 18, exclusions)
            }
        }
    }
}
