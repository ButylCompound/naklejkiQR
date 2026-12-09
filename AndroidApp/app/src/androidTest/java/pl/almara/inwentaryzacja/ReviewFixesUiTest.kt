package pl.almara.inwentaryzacja

import android.content.Intent
import android.content.IntentFilter
import android.database.sqlite.SQLiteDatabase
import android.os.SystemClock
import android.view.View
import android.view.accessibility.AccessibilityNodeInfo
import android.widget.AutoCompleteTextView
import android.widget.EditText
import android.widget.TextView
import androidx.test.core.app.ActivityScenario
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import androidx.work.WorkManager
import com.google.android.material.button.MaterialButton
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import java.io.File
import java.util.UUID

@RunWith(AndroidJUnit4::class)
class ReviewFixesUiTest {
    private val instrumentation = InstrumentationRegistry.getInstrumentation()
    private val context = instrumentation.targetContext

    private fun scan(activity: ScanActivity, text: String) {
        ScanActivity::class.java.getDeclaredMethod("onQr", String::class.java).apply {
            isAccessible = true
        }.invoke(activity, text)
    }

    @Test fun corruptPzAndCatalogueDoNotPreventOpeningFormsAndSavingManualEntries() {
        val previous = CatalogStore.get(context)
        val doc = PzStore.create(context)
        val corrupt = File(context.filesDir, "pz/" + UUID.randomUUID() + ".json").apply { writeText("{") }
        try {
            File(context.filesDir, "material-catalog.json").writeText("{}")
            CatalogStore.reload(context)
            ActivityScenario.launch<PzListActivity>(Intent(context, PzListActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)).use { scenario ->
                scenario.onActivity { assertFalse(it.isFinishing) }
            }
            ActivityScenario.launch<PzEntryActivity>(Intent(context, PzEntryActivity::class.java)
                .putExtra(PzDetailActivity.EXTRA_ID, doc.id).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)).use { scenario ->
                scenario.onActivity { activity ->
                    activity.findViewById<AutoCompleteTextView>(R.id.materialInput).setText("Materiał ręczny", false)
                    activity.findViewById<EditText>(R.id.lotInput).setText("LOT001")
                    activity.findViewById<EditText>(R.id.quantityInput).setText("25")
                    activity.findViewById<MaterialButton>(R.id.conditionOk).performClick()
                    activity.findViewById<View>(R.id.saveButton).performClick()
                }
            }
            assertEquals("Materiał ręczny", PzStore.get(context, doc.id)!!.items.single().materialName)
        } finally {
            PzStore.delete(context, doc.id)
            JsonFiles.delete(corrupt)
            if (previous == null) { JsonFiles.delete(File(context.filesDir, "material-catalog.json")); CatalogStore.reload(context) }
            else CatalogStore.replace(context, previous)
        }
    }

    @Test fun failedInventoryWriteDoesNotCrashOrIncrementTheCounterAndTheNextScanWorks() {
        instrumentation.uiAutomation.grantRuntimePermission(context.packageName, android.Manifest.permission.CAMERA)
        val session = SessionStore.createSession(context, "Write error " + UUID.randomUUID())!!
        val db = SQLiteDatabase.openDatabase(File(context.filesDir, "sessions/inventory.sqlite").absolutePath, null, SQLiteDatabase.OPEN_READWRITE)
        try {
            db.execSQL("CREATE TRIGGER reject_scan BEFORE INSERT ON scans BEGIN SELECT RAISE(ABORT, 'injected write failure'); END")
            ActivityScenario.launch<ScanActivity>(Intent(context, ScanActivity::class.java)
                .putExtra(ScanActivity.EXTRA_SESSION_ID, session.id).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)).use { scenario ->
                scenario.onActivity { activity ->
                    scan(activity, "Material | 25 kg | 2026-11-10 08:00")
                    assertFalse(activity.isFinishing)
                    assertEquals(context.getString(R.string.scanned_count, 0), activity.findViewById<TextView>(R.id.counterText).text.toString())
                }
                assertTrue(SessionStore.getSession(context, session.id)!!.items.isEmpty())
                db.execSQL("DROP TRIGGER reject_scan")
                scenario.onActivity { activity ->
                    scan(activity, "Material | 25 kg | 2026-11-10 08:00")
                    assertEquals(context.getString(R.string.scanned_count, 1), activity.findViewById<TextView>(R.id.counterText).text.toString())
                }
            }
            assertEquals(1, SessionStore.getSession(context, session.id)!!.items.size)
        } finally {
            db.execSQL("DROP TRIGGER IF EXISTS reject_scan")
            db.close()
            SessionStore.deleteSession(context, session.id)
        }
    }

    @Test fun rawMaterialScanShowsThePrintedNameAndSavesTheCompleteLabel() {
        instrumentation.uiAutomation.grantRuntimePermission(context.packageName, android.Manifest.permission.CAMERA)
        val session = SessionStore.createSession(context, "Raw scan " + UUID.randomUUID(), Session.TYPE_RAW)!!
        val raw = "PA 6 (7) | 25 kg | 2026-11-10 08:00 | JK | abcdefgh | LOT1"
        try {
            ActivityScenario.launch<ScanActivity>(Intent(context, ScanActivity::class.java)
                .putExtra(ScanActivity.EXTRA_SESSION_ID, session.id).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)).use { scenario ->
                scenario.onActivity { scan(it, raw) }
                assertEquals("PA 6 (7)", dialogNode("PA 6 (7)").text.toString())
                assertTrue(dialogNode(context.getString(R.string.add_pallet_count, 1))
                    .performAction(AccessibilityNodeInfo.ACTION_CLICK))
                instrumentation.waitForIdleSync()
                val saved = SessionStore.getSession(context, session.id)!!.items.single()
                assertEquals("PA 6 (7)", saved.product)
                assertEquals(raw, saved.raw)
            }
        } finally {
            SessionStore.deleteSession(context, session.id)
        }
    }

    @Test fun finalizedRwPrintAndShareFailuresStayOnTheDetailScreen() {
        val identityFile = File(context.noBackupFilesDir, "document-numbering.json")
        val previousIdentity = JsonFiles.read(identityFile)
        val doc = RwStore.create(context)
        RwStore.setPeople(context, doc.id, "Jan", "Ewa")
        RwStore.putItem(context, doc.id, QrParser.parse("Material | 25 kg | 2026-11-10 08:00", "now")!!)
        RwStore.finalize(context, doc.id)
        val blocked = File(context.filesDir, "rw_pdf/" + doc.id).apply {
            deleteRecursively()
            writeText("block PDF output")
        }
        try {
            ActivityScenario.launch<RwDetailActivity>(Intent(context, RwDetailActivity::class.java)
                .putExtra(RwDetailActivity.EXTRA_RW_ID, doc.id).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)).use { scenario ->
                scenario.onActivity { activity ->
                    activity.findViewById<View>(R.id.printButton).performClick()
                    assertFalse(activity.isFinishing)
                    activity.findViewById<View>(R.id.sendButton).performClick()
                    assertFalse(activity.isFinishing)
                }
            }
            assertTrue(blocked.isFile)
            assertNotNull(RwStore.get(context, doc.id))
        } finally {
            blocked.delete()
            JsonFiles.delete(File(context.filesDir, "rw/" + doc.id + ".json"))
            if (previousIdentity == null) JsonFiles.delete(identityFile) else JsonFiles.write(identityFile, previousIdentity)
        }
    }

    @Test fun rwWithNoServerReceiptShowsFallbackAndAcknowledgedPdfRequiresEmailConfirmation() {
        val before = Settings.serverUrls(context)
        val identityFile = File(context.noBackupFilesDir, "document-numbering.json")
        val previousIdentity = JsonFiles.read(identityFile)
        val doc = RwStore.create(context)
        val url = "http://127.0.0.1:1"
        Settings.setServerUrls(context, url)
        try {
            RwStore.setPeople(context, doc.id, "Jan", "Ewa")
            RwStore.putItem(context, doc.id, QrParser.parse("Material | 25 kg | 2026-11-10 08:00", "now")!!)
            ActivityScenario.launch<RwDetailActivity>(Intent(context, RwDetailActivity::class.java)
                .putExtra(RwDetailActivity.EXTRA_RW_ID, doc.id).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)).use { scenario ->
                scenario.onActivity {
                    assertFalse(it.findViewById<View>(R.id.printButton).isEnabled)
                    assertFalse(it.findViewById<View>(R.id.sendButton).isEnabled)
                    assertTrue(it.findViewById<View>(R.id.approveButton).isEnabled)
                    it.findViewById<View>(R.id.approveButton).performClick()
                }
                clickDialog(R.string.rw_confirm_yes)
                scenario.onActivity { assertEquals(View.VISIBLE, it.findViewById<View>(R.id.uploadProgress).visibility) }
                dialogNode(R.string.rw_upload_connect_wifi)
                val finalized = RwStore.get(context, doc.id)!!
                assertTrue(finalized.number.isNotEmpty())
                val pdf = File(context.filesDir, "rw_pdf/${doc.id}/${RwPdf.fileName(finalized)}")
                assertTrue(pdf.length() > 0)
                clickDialog(R.string.ok)
                val worker = WorkManager.getInstance(context)
                worker.cancelUniqueWork("warehouse-rw-sync-${doc.id}").result.get()
                DocumentBackups.acknowledge(context, "RW", doc.id, url, "0".repeat(64),
                    PzSummary.now(), Digests.sha256(pdf.readBytes()))
                scenario.onActivity {
                    assertEquals(View.GONE, it.findViewById<View>(R.id.approveButton).visibility)
                    assertTrue(it.findViewById<View>(R.id.printButton).isEnabled)
                    assertTrue(it.findViewById<View>(R.id.sendButton).isEnabled)
                    it.findViewById<View>(R.id.sendButton).performClick()
                }
                dialogNode(R.string.document_email_again_message)
                clickDialog(R.string.cancel)
            }
        } finally {
            Settings.setServerUrls(context, before.getOrNull(0).orEmpty(), before.getOrNull(1).orEmpty())
            WorkManager.getInstance(context).cancelUniqueWork("warehouse-rw-sync-${doc.id}").result.get()
            JsonFiles.delete(File(context.filesDir, "rw_backup/${doc.id}.json"))
            JsonFiles.delete(File(context.filesDir, "rw/${doc.id}.json"))
            File(context.filesDir, "rw_pdf/${doc.id}").deleteRecursively()
            if (previousIdentity == null) JsonFiles.delete(identityFile) else JsonFiles.write(identityFile, previousIdentity)
        }
    }

    @Test fun pzEmailRequiresConfirmationOnlyAfterTheServerAcknowledgesTheBackup() {
        val primary = Settings.serverUrl(context)
        val fallback = Settings.fallbackServerUrl(context)
        val identityFile = File(context.noBackupFilesDir, "document-numbering.json")
        val previousIdentity = JsonFiles.read(identityFile)
        val doc = PzStore.create(context)
        val url = "http://127.0.0.1:1"
        try {
            Settings.setServerUrls(context, url)
            PzStore.edit(context, doc.id) { it.copy(supplier = "Dostawca", receiver = "Jan", deliveryMatches = true) }
            PzStore.putEntry(context, doc.id, PzEntry(UUID.randomUUID().toString(), null, "PA 6", "0001", "",
                "25".toBigDecimal(), "kg", PzCondition.OK, "", PzSummary.now()))
            PzStore.approve(context, doc.id)

            ActivityScenario.launch<PzDetailActivity>(Intent(context, PzDetailActivity::class.java)
                .putExtra(PzDetailActivity.EXTRA_ID, doc.id).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)).use { scenario ->
                val chooser = instrumentation.addMonitor(IntentFilter(Intent.ACTION_CHOOSER), null, true)
                try {
                    fun email() = scenario.onActivity { it.findViewById<View>(R.id.emailButton).performClick() }
                    email()
                    assertEquals(1, chooser.hits)

                    PzBackupStore.acknowledge(context, doc.id, url, "0".repeat(64), PzSummary.now())
                    email()
                    dialogNode(R.string.pz_email_again_title)
                    assertEquals(1, chooser.hits)
                    clickDialog(R.string.cancel)
                    instrumentation.waitForIdleSync()
                    assertEquals(1, chooser.hits)

                    email()
                    clickDialog(R.string.pz_email)
                    instrumentation.waitForIdleSync()
                    assertEquals(2, chooser.hits)
                } finally {
                    instrumentation.removeMonitor(chooser)
                }
            }
        } finally {
            Settings.setServerUrls(context, primary, fallback)
            JsonFiles.delete(File(context.filesDir, "pz_backup/${doc.id}.json"))
            JsonFiles.delete(File(context.filesDir, "pz/${doc.id}.json"))
            File(context.filesDir, "pz_pdf/${doc.id}").deleteRecursively()
            if (previousIdentity == null) JsonFiles.delete(identityFile) else JsonFiles.write(identityFile, previousIdentity)
        }
    }

    private fun dialogNode(text: Int): AccessibilityNodeInfo = dialogNode(context.getString(text))

    private fun dialogNode(label: String): AccessibilityNodeInfo {
        val deadline = SystemClock.elapsedRealtime() + 15_000
        while (SystemClock.elapsedRealtime() < deadline) {
            instrumentation.uiAutomation.rootInActiveWindow?.findAccessibilityNodeInfosByText(label)
                ?.firstOrNull()?.let { return it }
            SystemClock.sleep(150)
        }
        throw AssertionError("Missing dialog text: $label")
    }

    private fun clickDialog(text: Int) {
        assertTrue(dialogNode(text).performAction(AccessibilityNodeInfo.ACTION_CLICK))
    }
}
