package pl.almara.inwentaryzacja

import android.content.Context
import androidx.lifecycle.LiveData
import androidx.lifecycle.MutableLiveData
import androidx.lifecycle.ViewModel
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull

internal class RwFinalizeViewModel : ViewModel() {
    sealed interface State {
        data object Idle : State
        data object Waiting : State
        data class Finished(val uploaded: Boolean) : State
        data class Failed(val error: Exception) : State
    }

    private val current = MutableLiveData<State>(State.Idle)
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    val state: LiveData<State> get() = current
    val waiting: Boolean get() = state.value == State.Waiting
    var autoUploadChecked = false
        private set

    fun start(context: Context, id: String) {
        if (state.value != State.Idle) return
        autoUploadChecked = true
        current.value = State.Waiting
        val app = context.applicationContext
        scope.launch {
            current.value = try {
                val uploaded = withContext(Dispatchers.IO) {
                    checkNotNull(RwStore.finalize(app, id))
                    if (DocumentBackups.hasRwPdf(app, id)) {
                        true
                    } else if (Settings.serverUrls(app).isEmpty()) {
                        false
                    } else {
                        SyncScheduler.request(app, rwId = id)
                        withTimeoutOrNull(UPLOAD_WAIT_MS) {
                            while (!DocumentBackups.hasRwPdf(app, id)) delay(200)
                            true
                        } == true
                    }
                }
                State.Finished(uploaded)
            } catch (error: CancellationException) {
                throw error
            } catch (error: Exception) {
                State.Failed(error)
            }
        }
    }

    fun consumeResult() {
        current.value = State.Idle
    }

    override fun onCleared() {
        scope.cancel()
    }

    companion object {
        private const val UPLOAD_WAIT_MS = 6_000L
    }
}
