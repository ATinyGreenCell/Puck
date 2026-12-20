package net.puck.watch

import android.content.Context
import android.net.Network
import android.net.nsd.NsdManager
import android.net.nsd.NsdServiceInfo
import android.os.Build
import android.util.Log
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import java.net.Inet4Address
import java.net.InetAddress
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.ThreadPoolExecutor
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Puck's server on this Wi-Fi, as it announces itself (mDNS, "_puck._tcp": the server's announce.py): where a paired
 * watch looks when the address it has leads nowhere, to follow its Puck to a new one.
 *
 * What is taken from an announcement: an address, a port and an id (a hash of the server's token). None of it is proof
 * of anything: anyone on the network can announce anything, the id included. Only the server's own answer, signed with
 * this watch's key, makes a found address Puck's (PuckClient.look). The id only says which one to try first.
 */
class Finder(private val context: Context, private val sdk: Int = Build.VERSION.SDK_INT) {

    data class Found(val host: String, val port: Int, val id: String) {
        val address get() = "$host:$port"
    }

    companion object {
        const val SERVICE = "_puck._tcp"
        private const val TAG = "PuckFind"
        /** After the first is found, this long for the others to come before any is resolved: the hinted one goes first. */
        const val GATHER_MS = 200L
        /** How long one resolve is waited for. Then it is given up on: stopped from Android 14, left behind before (resolve). */
        const val RESOLVE_MS = 2500L
        /** How long new ones are waited for: every Puck on a network answers within a second or so. */
        const val DISCOVER_MS = 3000L

        /** The instance name announce.py gives the Puck with this id: "Puck c0ff". */
        fun nameFor(id: String) = "Puck ${id.take(4)}"

        /** Which of these to resolve next: the one named after [hint] (the id last answered for), else the first found. */
        fun next(names: List<String>, hint: String): Int =
            names.indexOf(nameFor(hint)).takeIf { hint.isNotEmpty() && it >= 0 } ?: 0

        /**
         * Whether [address] ("192.168.1.77:8000") may be asked at all: an IPv4 address in the watch's own subnet on this
         * Wi-Fi ([own]: its addresses there, and their prefix lengths). Never a loopback, multicast or "any" address,
         * unless the Wi-Fi itself is loopback (only ever on a test machine).
         */
        fun onWifi(address: String, own: List<Pair<InetAddress, Int>>): Boolean {
            val host = address.substringBefore(':')
            if (!Regex("""\d{1,3}(\.\d{1,3}){3}""").matches(host)) return false
            val ip = runCatching { InetAddress.getByName(host) }.getOrNull() as? Inet4Address ?: return false
            if (ip.isAnyLocalAddress || ip.isMulticastAddress) return false
            if (ip.isLoopbackAddress && own.none { it.first.isLoopbackAddress }) return false
            return ServerCheck.onSameNetwork(address, own)
        }
    }

    /** Below Android 14, the NsdManager that resolves: null, the context's own, until a resolve is left behind in it. */
    @Volatile private var resolver: NsdManager? = null

    /**
     * Looks for Puck on [network] (the Wi-Fi asked for) for [timeoutMs] at most, handing each one found to [take] as it
     * is resolved, the one named after [hint] first. Each is asked beside the others, so one that takes the question and
     * never answers holds up none of them. The first that [take] makes something of ends the look; null if none did.
     */
    suspend fun <T : Any> look(hint: String, network: Network?, timeoutMs: Long = 6000, take: suspend (Found) -> T?): T? {
        val nsd = context.getSystemService(NsdManager::class.java) ?: return null
        val over = AtomicBoolean(false)
        val seen = Channel<NsdServiceInfo>(Channel.UNLIMITED)
        // Nothing in here may throw: on Android's own threads an exception ends the app. Once the look is over, whatever
        // is still on its way (Android goes on reporting services for a moment after it was told to stop) is dropped.
        val listener = object : NsdManager.DiscoveryListener {
            override fun onDiscoveryStarted(serviceType: String) {}
            override fun onDiscoveryStopped(serviceType: String) {}
            override fun onStartDiscoveryFailed(serviceType: String, errorCode: Int) {
                Log.w(TAG, "couldn't look for Puck on this network ($errorCode)")
                seen.close()
            }
            override fun onStopDiscoveryFailed(serviceType: String, errorCode: Int) {}
            override fun onServiceLost(service: NsdServiceInfo) {}
            override fun onServiceFound(service: NsdServiceInfo) {
                if (!over.get()) seen.trySend(service)   // never throws; once the look is over, its channel is closed too
            }
        }
        return try {
            // Android 13 and up: on the Wi-Fi asked for (the watch's default network is often the phone's link, where no
            // Puck is ever found). Its answers on a thread that goes by itself when idle: never shut, so never refusing one.
            if (network != null && sdk >= 33 && Build.VERSION.SDK_INT >= 33) {
                val answers = ThreadPoolExecutor(0, 1, 1, TimeUnit.SECONDS, LinkedBlockingQueue()) { r -> Thread(r, TAG).apply { isDaemon = true } }
                nsd.discoverServices(SERVICE, NsdManager.PROTOCOL_DNS_SD, network, answers, listener)
            } else {
                nsd.discoverServices(SERVICE, NsdManager.PROTOCOL_DNS_SD, listener)
            }
            withTimeoutOrNull(timeoutMs) { firstTaken(nsd, seen, hint, take) }
                .also { if (it == null) Log.i(TAG, "no Puck of ours found on this network") }
        } catch (e: Exception) {
            if (e is CancellationException) throw e
            Log.w(TAG, "couldn't look for Puck: $e")
            null
        } finally {
            over.set(true)
            seen.close()
            runCatching { nsd.stopServiceDiscovery(listener) }
        }
    }

    private suspend fun <T : Any> firstTaken(nsd: NsdManager, seen: Channel<NsdServiceInfo>, hint: String, take: suspend (Found) -> T?): T? =
        coroutineScope {
            val won = CompletableDeferred<T?>()
            val trying = launch {
                coroutineScope {   // ends when every one found has been asked, and has answered or given up
                    val pending = mutableListOf<NsdServiceInfo>()
                    var gathered = false
                    val quietBy = System.nanoTime() + DISCOVER_MS * 1_000_000
                    while (true) {
                        if (pending.isEmpty()) pending += withTimeoutOrNull(((quietBy - System.nanoTime()) / 1_000_000).coerceAtLeast(1)) {
                            seen.receiveCatching().getOrNull()
                        } ?: break
                        if (!gathered) { delay(GATHER_MS); gathered = true }
                        while (true) pending += seen.tryReceive().getOrNull() ?: break
                        val service = pending.removeAt(next(pending.map { it.serviceName.orEmpty() }, hint))
                        val found = resolve(nsd, service) ?: continue
                        launch { take(found)?.let { won.complete(it) } }
                    }
                }
                won.complete(null)
            }
            try { won.await() } finally { trying.cancel() }
        }

    private enum class Resolved { Yes, No, Busy, Late }

    /** One service's address, port and id (the old callback API: every Wear OS from 3 has it); null if it has none. */
    private suspend fun resolve(nsd: NsdManager, service: NsdServiceInfo): Found? {
        // (Each "sdk >= n" also asks Build itself: [sdk] is what tests set, Build what the build's own checks read.)
        if (sdk >= 34 && Build.VERSION.SDK_INT >= 34) return found(resolveOn(nsd, service, stoppable = true))
        // Before Android 14 NsdService resolves one service at a time for each client, and none can be stopped: one that
        // never answers holds its client for good, and every later resolve there is refused (FAILURE_ALREADY_ACTIVE). Each
        // NsdManager is a client of its own (a connection of its own to NsdService), and getSystemService keeps one per
        // ContextImpl, so a fresh ContextImpl (createConfigurationContext) gives a fresh client. One given up on is left
        // behind with its client, which keeps its connection until the app ends, and the next goes to a fresh one.
        val first = resolveOn(resolver ?: nsd, service, stoppable = false)
        if (first.first == Resolved.Late) { resolver = freshClient(); return null }
        if (first.first != Resolved.Busy) return found(first)
        resolver = freshClient() ?: return null   // the last look left one under way in it: once more, on a fresh one
        return found(resolveOn(resolver!!, service, stoppable = false).also { if (it.first == Resolved.Late) resolver = freshClient() })
    }

    private fun freshClient(): NsdManager? = runCatching {
        context.createConfigurationContext(android.content.res.Configuration()).getSystemService(NsdManager::class.java)
    }.onFailure { Log.w(TAG, "no fresh client to resolve with: $it") }.getOrNull()

    /** A resolve, waited for [RESOLVE_MS] at most. [stoppable] (Android 14 and up): one given up on, or still under way
     *  when the look ends or is called off, is stopped, so it can't hold up the next. */
    @Suppress("DEPRECATION")
    private suspend fun resolveOn(nsd: NsdManager, service: NsdServiceInfo, stoppable: Boolean): Pair<Resolved, NsdServiceInfo?> {
        val done = CompletableDeferred<Pair<Resolved, NsdServiceInfo?>>()
        val listener = object : NsdManager.ResolveListener {
            override fun onResolveFailed(info: NsdServiceInfo, errorCode: Int) {
                done.complete((if (errorCode == NsdManager.FAILURE_ALREADY_ACTIVE) Resolved.Busy else Resolved.No) to null)
            }
            override fun onServiceResolved(info: NsdServiceInfo) { done.complete(Resolved.Yes to info) }
        }
        try {
            nsd.resolveService(service, listener)
        } catch (e: Exception) {
            Log.w(TAG, "couldn't resolve ${service.serviceName}: $e")
            return Resolved.No to null
        }
        try {
            return withTimeoutOrNull(RESOLVE_MS) { done.await() } ?: (Resolved.Late to null)
        } finally {
            if (stoppable && Build.VERSION.SDK_INT >= 34 && !done.isCompleted) runCatching { nsd.stopServiceResolution(listener) }
        }
    }

    @Suppress("DEPRECATION")
    private fun found(resolved: Pair<Resolved, NsdServiceInfo?>): Found? {
        val info = resolved.second ?: return null
        val host = (if (sdk >= 34 && Build.VERSION.SDK_INT >= 34) info.hostAddresses.firstOrNull { it is Inet4Address } else info.host)
            ?.takeIf { it is Inet4Address }?.hostAddress ?: return null
        val id = info.attributes["id"]?.toString(Charsets.US_ASCII).orEmpty()
        if (info.port !in 1..65535 || !Regex("[0-9a-f]{12}").matches(id)) return null
        return Found(host, info.port, id)
    }
}
