package pl.almara.inwentaryzacja

import android.content.Intent
import android.os.Bundle
import android.view.View
import android.widget.BaseAdapter
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import androidx.lifecycle.ViewModelProvider
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import pl.almara.inwentaryzacja.databinding.ActivityRwDetailBinding
import pl.almara.inwentaryzacja.RwFinalizeViewModel.State

/** Szczegóły RW: wybór osób, edycja pozycji, zatwierdzenie i wydruk / wysyłka PDF. */
class RwDetailActivity : AppCompatActivity() {

    companion object {
        const val EXTRA_RW_ID = "rw_id"
    }

    private lateinit var binding: ActivityRwDetailBinding
    private lateinit var rwId: String
    private lateinit var doc: RwDocument
    private lateinit var selection: ItemSelection
    private val finalization by lazy { ViewModelProvider(this)[RwFinalizeViewModel::class.java] }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        binding = ActivityRwDetailBinding.inflate(layoutInflater)
        setContentView(binding.root)

        val id = intent.getStringExtra(EXTRA_RW_ID)
        if (id == null) {
            finish()
            return
        }
        rwId = id
        selection = ItemSelection(
            this, savedInstanceState?.getStringArrayList("selected_items").orEmpty(),
            onChanged = ::updateSelection,
            onDelete = { keys ->
                PzUi.guard(this) { RwStore.deleteItems(this, rwId, keys); refresh() }
            }
        )

        binding.toolbar.setNavigationOnClickListener { finish() }
        binding.requesterButton.setOnClickListener {
            pickPerson(Settings.requesters(this), doc.requester) { chosen ->
                PzUi.guard(this) { RwStore.setPeople(this, rwId, chosen, doc.manager); refresh() }
            }
        }
        binding.managerButton.setOnClickListener {
            pickPerson(Settings.managers(this), doc.manager) { chosen ->
                PzUi.guard(this) { RwStore.setPeople(this, rwId, doc.requester, chosen); refresh() }
            }
        }
        binding.itemsList.setOnItemClickListener { _, _, position, _ ->
            if (selection.active) selection.toggle(doc.items[position])
            else if (!locked()) editAmount(doc.items[position])
        }
        binding.itemsList.setOnItemLongClickListener { _, _, position, _ ->
            if (!locked()) selection.toggle(doc.items[position])
            true
        }
        binding.resumeButton.setOnClickListener {
            startActivity(
                Intent(this, RwScanActivity::class.java)
                    .putExtra(RwScanActivity.EXTRA_RW_ID, rwId)
                    .putExtra(RwScanActivity.EXTRA_RETURN_ONLY, true)
            )
        }
        binding.approveButton.setOnClickListener { confirmApproval() }
        binding.printButton.setOnClickListener {
            if (locked() && binding.printButton.isEnabled) PzUi.guard(this) { RwPdf.print(this, doc) }
        }
        binding.sendButton.setOnClickListener {
            if (locked() && binding.sendButton.isEnabled) sendPdf()
        }
        binding.deleteButton.setOnClickListener { confirmDeleteDoc() }
        RwStore.autoApprovals.observe(this) {
            if (::doc.isInitialized && !locked() && RwStore.get(this, rwId)?.autoApproved == true) {
                refresh()
                checkAutoUpload()
            }
        }
        finalization.state.observe(this, ::showFinalization)
    }

    override fun onResume() {
        super.onResume()
        refresh()
        checkAutoUpload()
    }

    private fun checkAutoUpload() {
        if (!isFinishing && !finalization.autoUploadChecked && doc.autoApproved &&
            !DocumentBackups.isBackedUp(this, "RW", rwId)) {
            finalization.start(this, rwId)
        }
    }

    private fun refresh() {
        val d = RwStore.get(this, rwId)
        if (d == null) {
            finish()
            return
        }
        doc = d
        val locked = d.number.isNotEmpty()
        binding.toolbar.title = d.number.ifEmpty { getString(R.string.rw_draft) }
        binding.toolbar.subtitle = when {
            d.autoApproved -> getString(R.string.rw_auto_approved)
            locked -> getString(R.string.rw_locked)
            else -> null
        }
        binding.requesterButton.text =
            getString(R.string.rw_requester_label, d.requester.ifEmpty { getString(R.string.rw_choose) })
        binding.managerButton.text =
            getString(R.string.rw_manager_label, d.manager.ifEmpty { getString(R.string.rw_choose) })
        binding.approveButton.visibility = if (locked) View.GONE else View.VISIBLE
        binding.resumeButton.visibility = if (locked) View.GONE else View.VISIBLE
        binding.deleteButton.visibility = if (locked) View.GONE else View.VISIBLE
        binding.itemsList.adapter = RwItemAdapter(this, d.items, selection)
        if (locked) selection.clear() else selection.retain(d.items)
    }

    private fun locked(): Boolean = doc.number.isNotEmpty()

    private fun pickPerson(people: List<String>, current: String, onPick: (String) -> Unit) {
        if (people.isEmpty()) {
            Toast.makeText(this, R.string.rw_no_people, Toast.LENGTH_LONG).show()
            return
        }
        val names = people.toTypedArray()
        MaterialAlertDialogBuilder(this)
            .setTitle(R.string.rw_choose_person)
            .setSingleChoiceItems(names, names.indexOf(current)) { dialog, which ->
                onPick(names[which])
                dialog.dismiss()
            }
            .setNegativeButton(R.string.cancel, null)
            .show()
    }

    private fun editAmount(item: ScanItem) {
        AmountPrompt.show(
            context = this,
            product = item.product,
            unit = item.unit,
            prefill = item.quantity,
            onOk = { amount ->
                PzUi.guard(this) { RwStore.setItemQuantity(this, rwId, item.sourceKey, amount); refresh() }
            }
        )
    }

    private fun updateSelection() {
        val editable = !selection.active && !finalization.waiting
        (binding.itemsList.adapter as? BaseAdapter)?.notifyDataSetChanged()
        binding.toolbar.visibility = if (selection.active) View.GONE else View.VISIBLE
        binding.requesterButton.isEnabled = editable && !locked()
        binding.managerButton.isEnabled = editable && !locked()
        binding.resumeButton.isEnabled = editable
        binding.approveButton.isEnabled = editable && !locked()
        binding.printButton.isEnabled = editable && locked()
        binding.sendButton.isEnabled = editable && locked()
        binding.deleteButton.isEnabled = editable
        binding.itemsList.isEnabled = !finalization.waiting
    }

    override fun onSaveInstanceState(outState: Bundle) {
        outState.putStringArrayList("selected_items", selection.saved())
        super.onSaveInstanceState(outState)
    }

    private fun confirmApproval() {
        if (locked() || !binding.approveButton.isEnabled) return
        if (doc.items.isEmpty()) {
            Toast.makeText(this, R.string.rw_no_items, Toast.LENGTH_SHORT).show()
            return
        }
        if (doc.requester.isEmpty() || doc.manager.isEmpty()) {
            Toast.makeText(this, R.string.rw_pick_people, Toast.LENGTH_SHORT).show()
            return
        }
        MaterialAlertDialogBuilder(this)
            .setTitle(R.string.rw_confirm_title)
            .setMessage(R.string.rw_confirm_message)
            .setPositiveButton(R.string.rw_confirm_yes) { _, _ ->
                finalization.start(this, rwId)
            }
            .setNegativeButton(R.string.cancel, null)
            .show()
    }

    private fun showFinalization(state: State) {
        binding.uploadProgress.visibility = if (state == State.Waiting) View.VISIBLE else View.GONE
        if (::doc.isInitialized) updateSelection()
        when (state) {
            State.Idle, State.Waiting -> Unit
            is State.Failed -> {
                finalization.consumeResult()
                PzUi.error(this, state.error)
            }
            is State.Finished -> {
                finalization.consumeResult()
                refresh()
                if (isFinishing) return
                if (!state.uploaded && !DocumentBackups.hasRwPdf(this, rwId)) {
                    MaterialAlertDialogBuilder(this)
                        .setTitle(R.string.rw_upload_unconfirmed)
                        .setMessage(R.string.rw_upload_connect_wifi)
                        .setPositiveButton(R.string.ok, null)
                        .show()
                }
            }
        }
    }

    private fun sendPdf() {
        if (DocumentBackups.hasRwPdf(this, rwId)) {
            MaterialAlertDialogBuilder(this)
                .setTitle(R.string.rw_email_again_title)
                .setMessage(R.string.document_email_again_message)
                .setPositiveButton(R.string.rw_send_pdf) { _, _ -> PzUi.guard(this) { RwPdf.share(this, doc) } }
                .setNegativeButton(R.string.cancel, null)
                .show()
        } else PzUi.guard(this) { RwPdf.share(this, doc) }
    }

    private fun confirmDeleteDoc() {
        if (locked()) return
        MaterialAlertDialogBuilder(this)
            .setTitle(R.string.rw_delete)
            .setMessage(getString(R.string.rw_delete_confirm, doc.number.ifEmpty { getString(R.string.rw_draft) }))
            .setPositiveButton(R.string.delete) { _, _ ->
                PzUi.guard(this) { RwStore.delete(this, rwId); finish() }
            }
            .setNegativeButton(R.string.cancel, null)
            .show()
    }
}
