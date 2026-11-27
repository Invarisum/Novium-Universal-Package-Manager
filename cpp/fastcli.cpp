// Optional native fast path for NUPM: --version and mistyped commands.
// Returns 3 to tell the launcher to fall through to the full Python CLI.
// Built by scripts/build_accelerator.py; never required for NUPM to work.
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

#ifndef NUPM_VERSION
#define NUPM_VERSION "1.4.0"
#endif

static const char* COMMANDS[] = {
    "add", "audit", "b", "benchmark", "bootstrap", "build", "bundle", "cache",
    "check", "ci", "clean", "completion", "config", "doctor", "download", "env",
    "explain", "export", "export-c-deps", "fetch", "fix", "fun", "git", "h",
    "harden", "help", "i", "import", "index", "info", "init", "install", "job",
    "joke", "keygen", "licenses", "lint", "list", "lock", "manifest", "new",
    "novium", "onboard", "outdated", "pack", "plugin", "profile", "prune",
    "publish", "quickstart", "r", "register", "register-cloud", "register-local",
    "reinstall", "remove", "repair", "rollback", "run", "runtime", "sbom",
    "search", "self-update", "serve", "setup", "share", "shell", "sign-index",
    "software", "stress", "sync", "t", "task", "test", "toolchain", "tree",
    "trust", "uninstall", "up", "up-self", "update", "upgrade", "vendor",
    "verify", "why", "why-not", "workspace", "x"
};

static int distance(const std::string& a, const std::string& b) {
    const size_t n = a.size(), m = b.size();
    std::vector<int> prev(m + 1), cur(m + 1);
    for (size_t j = 0; j <= m; ++j) prev[j] = static_cast<int>(j);
    for (size_t i = 1; i <= n; ++i) {
        cur[0] = static_cast<int>(i);
        for (size_t j = 1; j <= m; ++j) {
            int cost = a[i - 1] == b[j - 1] ? 0 : 1;
            int del = prev[j] + 1, ins = cur[j - 1] + 1, sub = prev[j - 1] + cost;
            cur[j] = del < ins ? del : ins;
            if (sub < cur[j]) cur[j] = sub;
        }
        prev.swap(cur);
    }
    return prev[m];
}

int main(int argc, char** argv) {
    if (argc >= 2 && (std::strcmp(argv[1], "--version") == 0 ||
                      std::strcmp(argv[1], "-V") == 0)) {
        std::printf("nupm %s\n", NUPM_VERSION);
        return 0;
    }
    std::string suspect;
    bool skip_value = false;
    for (int i = 1; i < argc; ++i) {
        std::string token = argv[i];
        if (skip_value) { skip_value = false; continue; }
        if (!token.empty() && token[0] == '-') {
            skip_value = token == "--registry";
            continue;
        }
        suspect = token;
        break;
    }
    if (suspect.empty()) return 3;
    for (const char* command : COMMANDS) {
        if (suspect == command) return 3;
    }
    std::string best;
    int best_distance = 1000;
    for (const char* command : COMMANDS) {
        int d = distance(suspect, command);
        if (d < best_distance) { best_distance = d; best = command; }
    }
    bool close = suspect.size() > 2 && best_distance <= 2;
    std::fprintf(stderr, "x nupm: error: unknown command '%s'\n", suspect.c_str());
    if (close) std::fprintf(stderr, "   Did you mean '%s'?\n", best.c_str());
    std::fprintf(stderr, "   Try: nupm %s\n", close ? best.c_str() : "help all");
    return 2;
}
