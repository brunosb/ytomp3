import com.android.apksig.ApkVerifier;
import java.io.File;
import java.security.MessageDigest;
import java.security.cert.X509Certificate;
import java.util.List;

/** Public, bounded SDK proof only; no CLI display parsing or signing inputs. */
public final class AndroidReleaseVerifier {
    public static void main(String[] args) {
        try {
            if (args.length != 1) {
                System.exit(1);
                return;
            }
            ApkVerifier.Result result = new ApkVerifier.Builder(new File(args[0])).build().verify();
            List<X509Certificate> certificates = result.getSignerCertificates();
            if (certificates.size() > 32) {
                System.exit(1);
                return;
            }
            StringBuilder hashes = new StringBuilder();
            MessageDigest sha256 = MessageDigest.getInstance("SHA-256");
            char[] hex = "0123456789abcdef".toCharArray();
            for (X509Certificate certificate : certificates) {
                if (hashes.length() > 0) hashes.append(',');
                hashes.append('"');
                for (byte value : sha256.digest(certificate.getEncoded())) {
                    hashes.append(hex[(value & 0xff) >>> 4]).append(hex[value & 0xf]);
                }
                hashes.append('"');
            }
            System.out.println("{\"verified\":" + result.isVerified()
                    + ",\"signer_count\":" + certificates.size()
                    + ",\"certificate_sha256\":[" + hashes + "]"
                    + ",\"schemes\":{\"v2\":" + result.isVerifiedUsingV2Scheme()
                    + ",\"v3\":" + result.isVerifiedUsingV3Scheme()
                    + ",\"v3.1\":" + result.isVerifiedUsingV31Scheme() + "}}");
            if (!result.isVerified()) System.exit(1);
        } catch (Exception | LinkageError failure) {
            System.exit(1);
        }
    }
}
