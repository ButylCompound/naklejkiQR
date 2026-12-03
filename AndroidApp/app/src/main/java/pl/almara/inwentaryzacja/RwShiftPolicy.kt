package pl.almara.inwentaryzacja

import java.time.Instant
import java.time.LocalDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.format.DateTimeParseException
import java.time.format.ResolverStyle
import java.util.Locale

internal object RwShiftPolicy {
    val zone: ZoneId = ZoneId.of("Europe/Warsaw")
    private val timestamp = DateTimeFormatter.ofPattern("uuuu-MM-dd HH:mm[:ss]", Locale.ROOT)
        .withResolverStyle(ResolverStyle.STRICT)

    fun timestamp(now: Instant): String = timestamp.format(now.atZone(zone))

    fun deadline(createdAt: String): Instant? {
        val created = try {
            LocalDateTime.parse(createdAt, timestamp)
        } catch (_: DateTimeParseException) {
            return null
        }
        val date = created.toLocalDate()
        val cutoff = when (created.hour) {
            in 0..5 -> date.atTime(8, 0)
            in 6..13 -> date.atTime(16, 0)
            in 14..21 -> date.plusDays(1).atStartOfDay()
            else -> date.plusDays(1).atTime(8, 0)
        }
        return cutoff.atZone(zone).toInstant()
    }

    fun nextCheck(now: Instant): Instant {
        val date = now.atZone(zone).toLocalDate()
        return listOf(date.atTime(8, 0), date.atTime(16, 0), date.plusDays(1).atStartOfDay())
            .map { it.atZone(zone).toInstant() }
            .first { it > now }
    }

    fun shouldApprove(doc: RwDocument, now: Instant): Boolean =
        doc.number.isEmpty() && doc.requester.isNotBlank() && doc.manager.isNotBlank() &&
            doc.items.isNotEmpty() && doc.items.all { it.quantity.isFinite() && it.quantity > 0 } &&
            deadline(doc.createdAt)?.let { now >= it } == true
}
