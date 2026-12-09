package pl.almara.inwentaryzacja

import java.util.UUID

object PalletExpansion {

    fun matching(item: ScanItem, existing: List<ScanItem>): List<ScanItem> =
        existing.filter { it.key == item.key }

    fun expand(item: ScanItem, count: Int): List<ScanItem> =
        List(count) { item.copy(inventoryRowId = UUID.randomUUID().toString()) }
}
