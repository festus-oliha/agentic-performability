# Statistical analysis of Section 3.13 (base R; betareg is optional).
#
#   Equation (3.8)  factorial model on logit(Y)
#   Equation (3.9)  partial eta squared
#   Tukey HSD post-hoc comparisons (Tukey, 1949)
#   Beta regression check (Ferrari & Cribari-Neto, 2004), if the betareg package is installed
#
# Usage (from the repository root):
#   Rscript analysis/anova.R results/screening/summary.csv screening
#   Rscript analysis/anova.R results/factorial/summary.csv factorial
#   Rscript analysis/anova.R results/retry/summary.csv retry

args <- commandArgs(trailingOnly = TRUE)
if (length(args) < 2) stop("Usage: Rscript analysis/anova.R <summary.csv> <screening|factorial|retry>")
d <- read.csv(args[1])
experiment <- args[2]

# Y lies in [0, 1]; squeeze away exact 0 and 1 before the logit (Smithson & Verkuilen style).
n <- nrow(d)
d$Y_sq <- (d$Y * (n - 1) + 0.5) / n
d$logitY <- log(d$Y_sq / (1 - d$Y_sq))

partial_eta_sq <- function(fit) {
  tab <- summary(fit)[[1]]
  ss <- tab[["Sum Sq"]]
  ss_err <- ss[length(ss)]
  data.frame(term = trimws(rownames(tab))[-nrow(tab)],
             df = tab[["Df"]][-nrow(tab)],
             F = round(tab[["F value"]][-nrow(tab)], 3),
             p = signif(tab[["Pr(>F)"]][-nrow(tab)], 4),
             partial_eta_sq = round(ss[-length(ss)] / (ss[-length(ss)] + ss_err), 4))
}

cat("Runs:", n, " Mean Y:", round(mean(d$Y), 4), "\n\n")

if (experiment == "screening") {
  # Main effects of the seven coded factors (two-factor interactions are aliased in pairs).
  coded <- grep("^coded_", names(d), value = TRUE)
  for (cc in coded) d[[cc]] <- factor(d[[cc]])
  f <- as.formula(paste("logitY ~", paste(coded, collapse = " + ")))
  fit <- aov(f, data = d)
  print(summary(fit))
  cat("\nEffect sizes (Equation 3.9):\n")
  res <- partial_eta_sq(fit)
  res <- res[order(-res$partial_eta_sq), ]
  print(res, row.names = FALSE)
  names_map <- c(coded_A = "replicas", coded_B = "load_frac", coded_C = "cb_failure_rate",
                 coded_D = "retries", coded_E = "timeout_ms", coded_F = "bulkhead_max",
                 coded_G = "hpa_target")
  cat("\nFactor key:\n"); print(names_map)
} else if (experiment == "factorial") {
  for (v in c("control", "load_frac", "fault", "replicas")) d[[v]] <- factor(d[[v]])
  fit <- aov(logitY ~ control * load_frac * fault * replicas, data = d)   # Equation (3.8)
  print(summary(fit))
  cat("\nEffect sizes (Equation 3.9):\n")
  print(partial_eta_sq(fit), row.names = FALSE)
  cat("\nH1: control x fault interaction - Tukey HSD:\n")
  print(TukeyHSD(fit, "control:fault"))
  cat("\nResidual normality (Shapiro-Wilk on a sample of up to 5000 residuals):\n")
  print(shapiro.test(head(residuals(fit), 5000)))
} else if (experiment == "retry") {
  d$kong_retries <- factor(d$kong_retries)
  d$retries <- factor(d$retries)
  fit <- aov(logitY ~ kong_retries * retries, data = d)
  print(summary(fit))
  print(partial_eta_sq(fit), row.names = FALSE)
  print(TukeyHSD(fit))
} else {
  stop("experiment must be screening, factorial or retry")
}

if (requireNamespace("betareg", quietly = TRUE)) {
  cat("\nBeta regression check (betareg):\n")
  rhs <- switch(experiment,
                screening = paste(grep("^coded_", names(d), value = TRUE), collapse = " + "),
                factorial = "control * fault + load_frac + replicas",
                retry = "kong_retries * retries")
  bfit <- betareg::betareg(as.formula(paste("Y_sq ~", rhs)), data = d)
  print(summary(bfit))
} else {
  cat("\n(Install the 'betareg' package for the beta regression check: install.packages('betareg'))\n")
}
