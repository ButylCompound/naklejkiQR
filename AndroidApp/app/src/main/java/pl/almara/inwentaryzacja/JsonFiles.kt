package pl.almara.inwentaryzacja

import android.util.AtomicFile
import androidx.core.util.readText
import androidx.core.util.writeText
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.time.DateTimeException
import org.json.JSONException

object JsonFiles {
    fun read(file: File): JSONObject? = read(file) { it }

    fun <T> read(file: File, decode: (JSONObject) -> T): T? = try {
        decode(JSONObject(AtomicFile(file).readText()))
    } catch (_: IOException) { null }
      catch (_: JSONException) { null }
      catch (_: IllegalArgumentException) { null }
      catch (_: DateTimeException) { null }

    fun write(file: File, value: JSONObject) = AtomicFile(file).writeText(value.toString())
    fun delete(file: File) = AtomicFile(file).delete()

    fun list(dir: File): List<File> = dir.listFiles { file ->
        file.name.endsWith(".json") || file.name.endsWith(".json.bak")
    }?.map { File(it.parentFile, it.name.removeSuffix(".bak")) }?.distinct().orEmpty()
}
