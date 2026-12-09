package pl.almara.inwentaryzacja

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class PalletExpansionTest {
    private fun sticker(product: String = "MAT (1)", quantity: String = "100 kg", date: String = "2026-10-16 08:00"): ScanItem {
        val raw = "$product | $quantity | $date | QC | aB3dE_fG | LOT-01"
        return QrParser.parse(raw, "2026-10-16 09:00:00")!!.copy(raw = raw)
    }

    @Test
    fun fiveThenThreeAddsEightPallets() {
        val first = PalletExpansion.expand(sticker(), 5)
        val more = PalletExpansion.expand(sticker(), 3)
        assertEquals(List(8) { "MAT (1)" }, (first + more).map { it.product })
        assertEquals("800 kg", Format.totals(first + more))
        assertEquals(5, PalletExpansion.matching(sticker(), first).size)
        assertEquals(8, (first + more).map { it.selectionKey }.toSet().size)
    }

    @Test
    fun allExpandedRowsKeepTheOriginalNameAndPayload() {
        for (name in listOf("PA 6", "ABC-123", "PA 6 (7)", "MAT 12 34")) {
            val item = sticker(name)
            val rows = PalletExpansion.expand(item, 3)
            assertEquals(List(3) { name }, rows.map { it.product })
            assertEquals(List(3) { item.raw }, rows.map { it.raw })
        }
    }

    @Test
    fun addedPalletsUseTheCurrentAlleyAndIdWithoutChangingExistingEntries() {
        val first = PalletExpansion.expand(sticker().copy(alley = "1", labelId = "00000001"), 5)
        val more = PalletExpansion.expand(sticker().copy(alley = "2", labelId = "00000002"), 3)
        assertTrue(first.all { it.alley == "1" && it.labelId == "00000001" })
        assertTrue(more.all { it.alley == "2" && it.labelId == "00000002" })
    }

    @Test
    fun differentNamesAndLabelDetailsHaveSeparateCounts() {
        val source = sticker()
        val first = PalletExpansion.expand(source, 5)
        for (other in listOf(
            sticker(quantity = "200 kg"),
            sticker(quantity = "100 szt."),
            sticker(date = "2026-10-17 08:00"),
            source.copy(initials = "AB"),
            sticker(product = "MAT (7)"),
            source.copy(lot = "LOT-02")
        )) {
            assertTrue(PalletExpansion.matching(other, first).isEmpty())
        }
    }

    @Test
    fun oldLabelsNewIdsAndUnitAliasesShareACount() {
        val old = QrParser.parse("MAT (1) | 100 kg | 2026-10-16 08:00 | QC", "now")!!
        val first = PalletExpansion.expand(old, 5)
        val recent = QrParser.parse("MAT (1) | 100 KG | 2026-10-16 08:00 | QC | 00000002", "now")!!
        assertEquals(5, PalletExpansion.matching(recent, first).size)
        val more = PalletExpansion.expand(recent, 3)
        assertTrue(more.all { it.labelId == "00000002" && it.unit == "kg" })
    }

    @Test
    fun idsDoNotChangePalletKeys() {
        val source = sticker()
        val withId = PalletExpansion.expand(source, 2)
        val withoutId = PalletExpansion.expand(source.copy(labelId = ""), 2)
        assertEquals(withoutId.map { it.key }, withId.map { it.key })
    }
}
