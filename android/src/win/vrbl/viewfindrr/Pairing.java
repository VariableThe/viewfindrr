package win.vrbl.viewfindrr;

import java.util.Locale;

/** Plain text invitation. Never serialize or log it; there is no URL handler. */
final class Pairing {
    final String host;
    final int port;
    final String fingerprint;
    final String pin;

    private Pairing(String host, int port, String fingerprint, String pin) {
        this.host = host;
        this.port = port;
        this.fingerprint = fingerprint;
        this.pin = pin;
    }

    static Pairing parse(String raw) {
        if (raw == null || raw.length() > 128) throw invalid();
        String[] parts = raw.split(":", -1);
        if (parts.length != 5 || !"vfr1".equals(parts[0])) throw invalid();
        return checked(parts[1], parts[2], parts[3], parts[4], 64);
    }

    static Pairing manual(String address, String fingerprint, String pin) {
        String[] parts = address.trim().split(":", -1);
        if (parts.length != 2) throw invalid();
        return checked(parts[0], parts[1], fingerprint.replaceAll("[ :\\-]", ""),
            pin.replace(" ", ""), 16);
    }

    private static Pairing checked(String host, String port, String fingerprint,
                                   String pin, int length) {
        // Numeric IPv4 only; scanning arbitrary barcodes must never trigger DNS,
        // web navigation, opening another app, or a public internet connection.
        String[] octets = host.split("\\.", -1);
        if (octets.length != 4) throw invalid();
        for (String octet : octets)
            if (!octet.matches("0|[1-9][0-9]{0,2}") || Integer.parseInt(octet) > 255)
                throw invalid();
        int a = Integer.parseInt(octets[0]), b = Integer.parseInt(octets[1]);
        if (!(a == 10 || (a == 192 && b == 168) || (a == 172 && b >= 16 && b <= 31)
             || (a == 100 && b >= 64 && b <= 127) || host.equals("127.0.0.1"))) throw invalid();
        if (!port.matches("[1-9][0-9]{0,4}") || Integer.parseInt(port) > 65535
             || !pin.matches("[0-9]{8}") || fingerprint.length() != length
             || !fingerprint.matches("[0-9a-fA-F]+")) throw invalid();
        return new Pairing(host, Integer.parseInt(port), fingerprint.toLowerCase(Locale.ROOT), pin);
    }

    private static IllegalArgumentException invalid() {
        return new IllegalArgumentException("Check the private IP:port, fingerprint and 8-digit PIN.");
    }
}
