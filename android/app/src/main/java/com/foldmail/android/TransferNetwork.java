package com.foldmail.android;

import android.net.ConnectivityManager;
import android.net.LinkAddress;
import android.net.LinkProperties;
import android.net.Network;
import android.net.NetworkCapabilities;

import org.json.JSONArray;

import java.io.IOException;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Map;

/** Pin the default physical network, including when a new Wi-Fi uses the same subnet. */
final class TransferNetwork {
    private final ConnectivityManager manager;
    private Network selected;

    TransferNetwork(ConnectivityManager manager) {
        this.manager = manager;
    }

    static boolean local(InetAddress address, int prefix) {
        if (!(address instanceof Inet4Address) || !address.isSiteLocalAddress() || prefix > 30) return false;
        byte[] bytes = address.getAddress();
        int first = bytes[0] & 255;
        if (prefix < (first == 10 ? 8 : first == 172 ? 12 : 16)) return false;
        int mask = -1 >>> prefix;
        int host = ((bytes[1] & 255) << 16 | (bytes[2] & 255) << 8 | (bytes[3] & 255)) & mask;
        return host != 0 && host != mask;
    }

    private Map<String, Integer> active(Network network) {
        if (network == null || !network.equals(manager.getActiveNetwork())) return Collections.emptyMap();
        NetworkCapabilities caps = manager.getNetworkCapabilities(network);
        if (caps == null || !caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_VPN)
                || caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN)
                || !(caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)
                || caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET))) return Collections.emptyMap();
        LinkProperties properties = manager.getLinkProperties(network);
        if (properties == null) return Collections.emptyMap();
        Map<String, Integer> result = new LinkedHashMap<>();
        for (LinkAddress link : properties.getLinkAddresses()) {
            if (local(link.getAddress(), link.getPrefixLength())) {
                result.put(link.getAddress().getHostAddress(), link.getPrefixLength());
            }
        }
        return result;
    }

    synchronized String addresses() {
        JSONArray result = new JSONArray();
        try {
            Network current = manager.getActiveNetwork();
            if (selected != null && !selected.equals(current)) {
                selected = null;
                return "[]"; // Force Transport.check() to close before it can use a replacement.
            }
            Map<String, Integer> addresses = active(current);
            selected = addresses.isEmpty() ? null : current;
            addresses.forEach((ip, prefix) -> result.put(ip + "/" + prefix));
        } catch (RuntimeException unavailable) {
            selected = null;
            return "[]";
        }
        return result.toString();
    }

    synchronized boolean bind(int fd, String localIp) {
        try {
            if (fd < 0 || selected == null || !active(selected).containsKey(localIp)) return false;
            Device.bindSocket(selected, fd);
            return active(selected).containsKey(localIp);
        } catch (IOException | RuntimeException unavailable) {
            return false;
        }
    }

    synchronized void reset() {
        selected = null;
    }
}
