package pl.almara.inwentaryzacja

import android.app.Application
import android.net.ConnectivityManager
import android.net.Network

class WarehouseApplication : Application() {
    override fun onCreate() {
        super.onCreate()
        CatalogStore.get(this)
        LabelRuleStore.get(this)
        val connectivity = getSystemService(ConnectivityManager::class.java)
        var current = connectivity.activeNetwork
        connectivity.registerDefaultNetworkCallback(object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) {
                if (current == network) return
                current = network
                if (Settings.serverUrls(this@WarehouseApplication).isNotEmpty())
                    SyncScheduler.request(this@WarehouseApplication, refreshData = true)
            }

            override fun onLost(network: Network) {
                if (current == network) current = null
            }
        })
    }
}
