package ng.uniben.apm;

/**
 * Static configuration read once from environment variables at start-up.
 * Resilience settings, which can change at runtime, live in {@link ResilienceSettings}.
 */
public final class Config {

    /** One of: ingest, triage, alert, notification. */
    public final String role;
    public final int port;

    /** Base URL of the next service in the chain (empty for notification). */
    public final String downstreamUrl;

    /** JDBC URL of PostgreSQL. Empty means an in-memory store (local testing only). */
    public final String dbUrl;
    public final String dbUser;
    public final String dbPassword;
    public final int dbPoolSize;

    /** Simulated processing time of the Triage service (CPU work, milliseconds). */
    public final int workMs;
    /** Simulated delivery time of the Notification service (milliseconds). */
    public final int notifyMs;

    /** Optional token required on /admin endpoints (empty disables the check). */
    public final String adminToken;

    private Config() {
        role = env("SERVICE_ROLE", "ingest").toLowerCase();
        port = Integer.parseInt(env("PORT", "8080"));
        downstreamUrl = env("DOWNSTREAM_URL", "");
        dbUrl = env("DB_URL", "");
        dbUser = env("DB_USER", "apm");
        dbPassword = env("DB_PASSWORD", "apm");
        dbPoolSize = Integer.parseInt(env("DB_POOL_SIZE", "10"));
        workMs = Integer.parseInt(env("WORK_MS", "5"));
        notifyMs = Integer.parseInt(env("NOTIFY_MS", "10"));
        adminToken = env("ADMIN_TOKEN", "");
    }

    public static Config fromEnv() {
        Config c = new Config();
        switch (c.role) {
            case "ingest", "triage", "alert", "notification" -> { }
            default -> throw new IllegalArgumentException("Unknown SERVICE_ROLE: " + c.role);
        }
        if (!c.role.equals("notification") && c.downstreamUrl.isBlank()) {
            throw new IllegalArgumentException("DOWNSTREAM_URL is required for role " + c.role);
        }
        return c;
    }

    static String env(String key, String def) {
        String v = System.getenv(key);
        return (v == null || v.isBlank()) ? def : v.trim();
    }
}
