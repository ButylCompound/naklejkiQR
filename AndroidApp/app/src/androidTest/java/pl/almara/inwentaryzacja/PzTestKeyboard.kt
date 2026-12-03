package pl.almara.inwentaryzacja

import android.inputmethodservice.InputMethodService
import android.widget.Button

class PzTestKeyboard : InputMethodService() {
    override fun onCreateInputView() = Button(this).apply {
        text = "Type invoice character"
        minimumHeight = 200
        setOnClickListener { currentInputConnection?.commitText("X", 1) }
    }
}
