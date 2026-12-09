package pl.almara.inwentaryzacja

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.time.OffsetDateTime

data class CatalogMaterial(val id: String, val name: String) {
    override fun toString(): String = name
}

data class MaterialCatalog(val updatedAt: String, val materials: List<CatalogMaterial>, val suppliers: List<String> = emptyList()) {
    companion object {
        fun parse(value: JSONObject): MaterialCatalog {
            val updatedAt = value.getString("updatedAt")
            OffsetDateTime.parse(updatedAt)
            val rows = value.getJSONArray("materials")
            val materials = (0 until rows.length()).map { index ->
                val item = rows.getJSONObject(index)
                CatalogMaterial(item.getString("id").trim(), item.getString("name").trim())
            }
            require(materials.all { it.id.isNotEmpty() && it.name.isNotEmpty() })
            require(materials.map { it.id }.distinct().size == materials.size)
            val names = value.getJSONArray("suppliers")
            val suppliers = (0 until names.length()).map { names.getString(it).trim() }.filter { it.isNotEmpty() }.distinct()
            return MaterialCatalog(updatedAt, materials, suppliers)
        }
    }

    fun resolve(name: String, selectedId: String? = null): CatalogMaterial? {
        val matches = materials.filter { materialName(it.name) == materialName(name) }
        return matches.find { it.id == selectedId } ?: matches.singleOrNull()
    }

    fun matchScanned(name: String, id: String? = null): CatalogMaterial? {
        materials.find { it.id == id }?.let { return it }
        val names = materials.map { it to FuzzyText.normalize(it.name) }
        val exact = names.filter { it.second == FuzzyText.normalize(name) }
        if (exact.isNotEmpty()) return exact.singleOrNull()?.first
        val words = Regex("[\\p{L}\\p{N}]+").findAll(name).map { FuzzyText.normalize(it.value) }.toList()
        val fragments = words.indices.flatMap { start ->
            (start + 1..words.size).map { end -> words.subList(start, end).joinToString("") }
        }.toSet()
        return names.filter { it.second in fragments }.singleOrNull()?.first
    }

    fun json(): JSONObject = JSONObject().put("updatedAt", updatedAt).put("materials", JSONArray().apply {
        materials.forEach { row -> put(JSONObject().put("id", row.id).put("name", row.name)) }
    }).put("suppliers", JSONArray(suppliers))
}

internal fun materialName(value: String): String = value.trim().replace(Regex("\\s+"), " ").lowercase(java.util.Locale.ROOT)

object CatalogStore {
    private fun file(context: Context) = File(context.filesDir, "material-catalog.json")

    private val cache = mutableMapOf<String, MaterialCatalog?>()

    @Synchronized
    fun get(context: Context): MaterialCatalog? {
        val path = file(context)
        if (!cache.containsKey(path.absolutePath)) cache[path.absolutePath] = JsonFiles.read(path, MaterialCatalog::parse)
        return cache[path.absolutePath]
    }

    @Synchronized
    fun reload(context: Context): MaterialCatalog? {
        cache.remove(file(context).absolutePath)
        return get(context)
    }

    @Synchronized
    fun replace(context: Context, catalog: MaterialCatalog) {
        JsonFiles.write(file(context), catalog.json())
        cache[file(context).absolutePath] = catalog
    }
}
