package ng.uniben.apm;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.javalin.Javalin;
import io.javalin.http.Context;
import io.micrometer.core.instrument.Timer;
import io.micrometer.core.instrument.binder.jvm.JvmGcMetrics;
import io.micrometer.core.instrument.binder.jvm.JvmMemoryMetrics;
import io.micrometer.core.instrument.binder.jvm.JvmThreadMetrics;
import io.micrometer.core.instrument.binder.system.ProcessorMetrics;
import io.micrometer.prometheusmetrics.PrometheusConfig;
import io.micrometer.prometheusmetrics.PrometheusMeterRegistry;

import java.util.Map;
import java.util.concurrent.TimeUnit;

/**
 * One executable for the four services of the remote patient monitoring application.
 * SERVICE_ROLE selects the behaviour:
 *
 *   ingest        POST /vitals   store the reading; critical readings go on to Triage
 *   triage        POST /triage   assess severity (CPU work), then call Alert
 *   alert         POST /alert    record the alert, then call Notification
 *   notification  POST /notify   simulate delivery to the clinician
 *
 * Request classes (Section 3.4 of the thesis):
 *   routine  = Ingest -> database only
 *   critical = Ingest -> Triage -> Alert -> Notification
 *
 * Every response carries "outcome": "ok" (full service) or "degraded" (fallback used),
 * which the analysis maps to q_i = 1 or q_i = alpha in Equation (3.1). Failures return 503.
 *
 * Common endpoints: GET /health, GET /metrics (Prometheus), GET|POST /admin/config,
 * GET|POST /admin/fault and POST /admin/fault/clear (built-in latency and CPU faults, Table 3.4).
 */
public final class App {

    static final ObjectMapper MAPPER = new ObjectMapper();

    private final Config cfg;
    private final PrometheusMeterRegistry registry = new PrometheusMeterRegistry(PrometheusConfig.DEFAULT);
    private final Store store;
    private final ResilientClient downstream; // null for notification
    private final FaultInjector faults;

    App(Config cfg) {
        this.cfg = cfg;
        new JvmMemoryMetrics().bindTo(registry);
        new JvmGcMetrics().bindTo(registry);
        new JvmThreadMetrics().bindTo(registry);
        new ProcessorMetrics().bindTo(registry);
        registry.config().commonTags("service", cfg.role);

        boolean needsDb = cfg.role.equals("ingest") || cfg.role.equals("alert");
        this.store = needsDb ? Store.create(cfg) : null;
        this.faults = new FaultInjector(registry);
        this.downstream = cfg.role.equals("notification") ? null
                : new ResilientClient(cfg.downstreamUrl, ResilienceSettings.fromEnv(), registry, faults);
    }

    public static void main(String[] args) {
        Config cfg = Config.fromEnv();
        new App(cfg).start();
    }

    Javalin start() {
        Javalin app = Javalin.create(c -> c.showJavalinBanner = false);

        // Server-side timing per route and outcome (client-side latency is measured by k6).
        app.before(ctx -> ctx.attribute("t0", System.nanoTime()));
        app.after(ctx -> {
            Long t0 = ctx.attribute("t0");
            if (t0 == null || ctx.path().startsWith("/metrics") || ctx.path().startsWith("/health")) return;
            Timer.builder("apm_http_server_requests")
                    .tag("route", ctx.path())
                    .tag("status", String.valueOf(ctx.statusCode()))
                    .register(registry)
                    .record(System.nanoTime() - t0, TimeUnit.NANOSECONDS);
        });

        app.get("/health", ctx -> ctx.result("ok"));
        app.get("/metrics", ctx -> ctx.contentType("text/plain; version=0.0.4; charset=utf-8")
                .result(registry.scrape()));
        app.get("/admin/config", this::getConfig);
        app.post("/admin/config", this::setConfig);
        app.get("/admin/fault", ctx -> json(ctx, 200, faults.current().toMap()));
        app.post("/admin/fault", this::setFault);
        app.post("/admin/fault/clear", this::clearFault);

        switch (cfg.role) {
            case "ingest" -> app.post("/vitals", this::ingest);
            case "triage" -> app.post("/triage", this::triage);
            case "alert" -> app.post("/alert", this::alert);
            case "notification" -> app.post("/notify", this::notifyClinician);
            default -> throw new IllegalStateException(cfg.role);
        }

        app.exception(IllegalArgumentException.class,
                (e, ctx) -> jsonQuiet(ctx, 400, Map.of("error", String.valueOf(e.getMessage()))));
        app.exception(Exception.class,
                (e, ctx) -> jsonQuiet(ctx, 503, Map.of("outcome", "failed", "error", String.valueOf(e))));

        app.start(cfg.port);
        System.out.println("apm-service started: role=" + cfg.role + " port=" + cfg.port);
        return app;
    }

    // ---------------------------------------------------------------- roles

    /** Ingest: stores every reading; forwards critical readings along the alert chain. */
    private void ingest(Context ctx) throws Exception {
        JsonNode in = MAPPER.readTree(ctx.body());
        String requestId = in.path("requestId").asText("");
        String patientId = in.path("patientId").asText("unknown");
        String cls = in.path("cls").asText("routine");
        int hr = in.path("hr").asInt(0);
        int spo2 = in.path("spo2").asInt(0);

        store.saveReading(requestId, patientId, cls, hr, spo2);

        if (!cls.equals("critical")) {
            json(ctx, 200, Map.of("outcome", "ok", "cls", cls));
            return;
        }
        try {
            downstream.post("/triage", ctx.body());
            json(ctx, 200, Map.of("outcome", "ok", "cls", cls));
        } catch (Exception e) {
            if (downstream.settings().fallbackEnabled()) {
                // Graceful degradation: queue the alert locally so it is not lost,
                // and tell the client that the response is degraded (q_i = alpha).
                store.saveAlert(requestId, patientId, severity(hr, spo2), "pending");
                json(ctx, 200, Map.of("outcome", "degraded", "cls", cls, "reason", e.getClass().getSimpleName()));
            } else {
                json(ctx, 503, Map.of("outcome", "failed", "cls", cls, "reason", e.getClass().getSimpleName()));
            }
        }
    }

    /** Triage: simulated assessment work, then forward to Alert. Failures propagate upstream. */
    private void triage(Context ctx) throws Exception {
        JsonNode in = MAPPER.readTree(ctx.body());
        int sev = severity(in.path("hr").asInt(0), in.path("spo2").asInt(0));
        burnCpu(cfg.workMs);
        ObjectNode out = ((ObjectNode) in).put("severity", sev);
        downstream.post("/alert", MAPPER.writeValueAsString(out));
        json(ctx, 200, Map.of("outcome", "ok", "severity", sev));
    }

    /** Alert: record the alert, then ask Notification to deliver it. */
    private void alert(Context ctx) throws Exception {
        JsonNode in = MAPPER.readTree(ctx.body());
        store.saveAlert(in.path("requestId").asText(""), in.path("patientId").asText("unknown"),
                in.path("severity").asInt(0), "created");
        downstream.post("/notify", ctx.body());
        json(ctx, 200, Map.of("outcome", "ok"));
    }

    /** Notification: simulated delivery delay. */
    private void notifyClinician(Context ctx) throws Exception {
        Thread.sleep(cfg.notifyMs);
        json(ctx, 200, Map.of("outcome", "ok"));
    }

    // ---------------------------------------------------------------- admin (Phase 2 actuator)

    private void getConfig(Context ctx) throws Exception {
        if (downstream == null) { json(ctx, 200, Map.of("role", cfg.role, "resilience", "n/a")); return; }
        json(ctx, 200, Map.of("role", cfg.role, "resilience", downstream.settings().toMap()));
    }

    private void setConfig(Context ctx) throws Exception {
        if (!cfg.adminToken.isBlank() && !cfg.adminToken.equals(ctx.header("X-Admin-Token"))) {
            json(ctx, 401, Map.of("error", "missing or wrong X-Admin-Token"));
            return;
        }
        if (downstream == null) { json(ctx, 409, Map.of("error", "notification has no downstream")); return; }
        ResilienceSettings next = downstream.settings().merge(MAPPER.readTree(ctx.body()));
        downstream.apply(next);
        System.out.println("Resilience settings updated: " + next);
        json(ctx, 200, Map.of("role", cfg.role, "resilience", next.toMap()));
    }

    // ---------------------------------------------------------------- fault switch (experiments)

    /** Body: {"delayMs":200,"jitterMs":10,"cpuWorkers":0,"cpuLoad":0,"durationS":120}. */
    private void setFault(Context ctx) throws Exception {
        if (!authorised(ctx)) return;
        JsonNode b = MAPPER.readTree(ctx.body().isBlank() ? "{}" : ctx.body());
        FaultInjector.Fault f = faults.set(b.path("delayMs").asInt(0), b.path("jitterMs").asInt(0),
                b.path("cpuWorkers").asInt(0), b.path("cpuLoad").asInt(0), b.path("durationS").asInt(120));
        System.out.println("Fault set: " + f);
        json(ctx, 200, faults.current().toMap());
    }

    private void clearFault(Context ctx) throws Exception {
        if (!authorised(ctx)) return;
        faults.clear();
        System.out.println("Fault cleared");
        json(ctx, 200, faults.current().toMap());
    }

    private boolean authorised(Context ctx) throws Exception {
        if (!cfg.adminToken.isBlank() && !cfg.adminToken.equals(ctx.header("X-Admin-Token"))) {
            json(ctx, 401, Map.of("error", "missing or wrong X-Admin-Token"));
            return false;
        }
        return true;
    }

    // ---------------------------------------------------------------- helpers

    /** Simple early-warning style score: higher is more urgent. */
    static int severity(int hr, int spo2) {
        int s = 0;
        if (hr >= 130 || hr <= 40) s += 3; else if (hr >= 110 || hr <= 50) s += 2;
        if (spo2 > 0 && spo2 <= 91) s += 3; else if (spo2 > 0 && spo2 <= 93) s += 2;
        return s;
    }

    /** Busy-wait to model CPU-bound processing, so CPU-stress faults have a real effect. */
    static void burnCpu(int ms) {
        long end = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(ms);
        double x = 0;
        while (System.nanoTime() < end) { x += Math.sqrt(x + 1); }
        if (x < 0) System.out.print(""); // keep the loop from being optimised away
    }

    /** Variant for exception handlers, which may not throw checked exceptions. */
    static void jsonQuiet(Context ctx, int status, Object body) {
        try {
            json(ctx, status, body);
        } catch (Exception e) {
            ctx.status(status).result("{}");
        }
    }

    static void json(Context ctx, int status, Object body) throws Exception {
        ctx.status(status).contentType("application/json").result(MAPPER.writeValueAsString(body));
    }
}
