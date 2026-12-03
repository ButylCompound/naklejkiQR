package pl.almara.inwentaryzacja

import org.junit.Assert.*
import org.junit.Test
import java.time.Instant
import java.time.LocalDateTime

class RwShiftPolicyTest {
    private fun warsaw(value: String): Instant =
        LocalDateTime.parse(value.replace(' ', 'T')).atZone(RwShiftPolicy.zone).toInstant()

    @Test fun shiftBoundariesAssignEachDraftToExactlyOneShift() {
        val cutoffs = mapOf(
            "2026-12-02 05:59:59" to "2026-12-02 08:00",
            "2026-12-02 06:00:00" to "2026-12-02 16:00",
            "2026-12-02 13:59:59" to "2026-12-02 16:00",
            "2026-12-02 14:00:00" to "2026-12-03 00:00",
            "2026-12-02 21:59:59" to "2026-12-03 00:00",
            "2026-12-02 22:00:00" to "2026-12-03 08:00",
            "2026-12-03 00:00:00" to "2026-12-03 08:00"
        )
        for ((createdAt, cutoff) in cutoffs) {
            val doc = draft(createdAt)
            assertFalse(createdAt, RwShiftPolicy.shouldApprove(doc, warsaw(cutoff).minusSeconds(1)))
            assertTrue(createdAt, RwShiftPolicy.shouldApprove(doc, warsaw(cutoff)))
        }
    }

    @Test fun precedingShiftCanCloseWhileCurrentShiftStaysOpen() {
        val precedingToCurrent = listOf(
            Triple("2026-12-02 02:00", "2026-12-02 06:00", "2026-12-02 08:00"),
            Triple("2026-12-02 06:00", "2026-12-02 14:00", "2026-12-02 16:00"),
            Triple("2026-12-02 14:00", "2026-12-02 22:00", "2026-12-03 00:00")
        )
        for ((oldDraft, currentDraft, checkAt) in precedingToCurrent) {
            assertTrue(RwShiftPolicy.shouldApprove(draft(oldDraft), warsaw(checkAt)))
            assertFalse(RwShiftPolicy.shouldApprove(draft(currentDraft), warsaw(checkAt)))
        }
    }

    @Test fun overnightDeadlineUsesWarsawTimeAcrossClockChangesAndNewYear() {
        assertEquals(Instant.parse("2026-03-29T06:00:00Z"), RwShiftPolicy.deadline("2026-03-28 22:00:00"))
        assertEquals(Instant.parse("2026-10-25T07:00:00Z"), RwShiftPolicy.deadline("2026-10-24 22:00:00"))
        assertEquals(warsaw("2027-01-01 08:00"), RwShiftPolicy.deadline("2026-12-31 22:00:00"))
        assertEquals(warsaw("2027-01-01 00:00"), RwShiftPolicy.nextCheck(warsaw("2026-12-31 16:00")))
        assertEquals(warsaw("2027-01-01 08:00"), RwShiftPolicy.nextCheck(warsaw("2027-01-01 00:00")))
        assertNull(RwShiftPolicy.deadline("2026-02-29 06:00:00"))
    }

    private fun draft(createdAt: String) = RwDocument("id", "", createdAt, "Jan", "Ewa",
        mutableListOf(ScanItem("PA 6", 20.0, "kg", "", "", "", "")))
}
