// Optional native fast path for NUPM: --version, typo correction, tiny fun
// commands, plus a client for the persistent daemon. Returns 3 to tell the
// launcher to fall through to the full Python CLI. Never required to run NUPM.
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <string>
#include <vector>

#ifdef _WIN32
#include <winsock2.h>
#include <ws2tcpip.h>
#pragma comment(lib, "ws2_32.lib")
#else
#include <arpa/inet.h>
#include <netdb.h>
#include <sys/socket.h>
#include <unistd.h>
#endif

#ifndef NUPM_VERSION
#define NUPM_VERSION "1.4.0"
#endif

static const char* COMMANDS[] = {
    "add", "audit", "b", "benchmark", "bootstrap", "build", "bundle", "cache",
    "check", "ci", "clean", "completion", "config", "daemon", "doctor",
    "download", "env", "explain", "export", "export-c-deps", "fetch", "fix",
    "fun", "git", "h", "harden", "help", "i", "import", "index", "info",
    "init", "install", "job", "joke", "keygen", "licenses", "lint", "list",
    "lock", "manifest", "new", "novium", "onboard", "outdated", "pack",
    "plugin", "profile", "prune", "publish", "quickstart", "r", "register",
    "register-cloud", "register-local", "reinstall", "remove", "repair",
    "rollback", "run", "runtime", "sbom", "search", "self-update", "serve",
    "setup", "share", "shell", "sign-index", "software", "stress", "sync",
    "t", "task", "test", "toolchain", "tree", "trust", "uninstall", "up",
    "up-self", "update", "upgrade", "vendor", "verify", "why", "why-not",
    "workspace", "x"
};

static const char* JOKES[] = {
    "Why did the function get promoted? It had excellent scope.",
    "A SQL query walks into a bar, approaches two tables and asks: 'Mind if I JOIN you?'",
    "It's not a bug, it's an undocumented feature.",
    "The network is reliable. The network is reliable. (citation needed)",
    "I would tell you a UDP joke, but you might not get it.",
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

static std::string daemon_file() {
    const char* override = std::getenv("NOVIUM_DAEMON_FILE");
    if (override && *override) return std::string(override);
#ifdef _WIN32
    const char* temp = std::getenv("TEMP");
    return std::string(temp ? temp : "C:\\Windows\\Temp") + "\\novium-daemon.txt";
#else
    return "/tmp/novium-daemon.txt";
#endif
}

static bool read_all(int sock, void* buffer, size_t size) {
    char* cursor = static_cast<char*>(buffer);
    size_t left = size;
    while (left) {
        int got = recv(sock, cursor, static_cast<int>(left), 0);
        if (got <= 0) return false;
        cursor += got;
        left -= static_cast<size_t>(got);
    }
    return true;
}

static void put32(std::string& out, uint32_t value) {
    for (int i = 0; i < 4; ++i) out.push_back(static_cast<char>((value >> (8 * i)) & 0xff));
}

static uint32_t get32(const char* data) {
    uint32_t value = 0;
    for (int i = 0; i < 4; ++i)
        value |= static_cast<uint32_t>(static_cast<unsigned char>(data[i])) << (8 * i);
    return value;
}

// Returns 3 if no daemon is available; otherwise writes output and returns
// the command's exit code.
static int try_daemon(int argc, char** argv) {
#ifdef _WIN32
    WSADATA wsa;
    if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0) return 3;
#endif
    std::ifstream file(daemon_file().c_str());
    std::string port_text, token;
    if (!std::getline(file, port_text) || !std::getline(file, token)) {
#ifdef _WIN32
        WSACleanup();
#endif
        return 3;
    }
    int port = std::atoi(port_text.c_str());
    int sock = static_cast<int>(socket(AF_INET, SOCK_STREAM, 0));
    if (sock < 0) {
#ifdef _WIN32
        WSACleanup();
#endif
        return 3;
    }
    sockaddr_in address;
    std::memset(&address, 0, sizeof(address));
    address.sin_family = AF_INET;
    address.sin_port = htons(static_cast<unsigned short>(port));
    inet_pton(AF_INET, "127.0.0.1", &address.sin_addr);
    if (connect(sock, reinterpret_cast<sockaddr*>(&address), sizeof(address)) != 0) {
#ifdef _WIN32
        closesocket(sock); WSACleanup();
#else
        close(sock);
#endif
        return 3;
    }
    std::string payload("NUPM", 4);
    put32(payload, static_cast<uint32_t>(token.size()));
    payload += token;
    put32(payload, static_cast<uint32_t>(argc - 1));
    for (int i = 1; i < argc; ++i) {
        std::string arg(argv[i]);
        put32(payload, static_cast<uint32_t>(arg.size()));
        payload += arg;
    }
    if (send(sock, payload.data(), static_cast<int>(payload.size()), 0) < 0) return 3;
    char header[8];
    if (!read_all(sock, header, 8)) return 3;
    uint32_t code = get32(header);
    uint32_t out_size = get32(header + 4);
    std::string out(out_size, '\0');
    if (out_size && !read_all(sock, &out[0], out_size)) return 3;
    char err_header[4];
    if (!read_all(sock, err_header, 4)) return 3;
    uint32_t err_size = get32(err_header);
    std::string err(err_size, '\0');
    if (err_size && !read_all(sock, &err[0], err_size)) return 3;
    std::fwrite(out.data(), 1, out.size(), stdout);
    std::fwrite(err.data(), 1, err.size(), stderr);
#ifdef _WIN32
    closesocket(sock); WSACleanup();
#else
    close(sock);
#endif
    return static_cast<int>(code);
}

int main(int argc, char** argv) {
    if (argc >= 2 && (std::strcmp(argv[1], "--version") == 0 ||
                      std::strcmp(argv[1], "-V") == 0)) {
        std::printf("nupm %s\n", NUPM_VERSION);
        return 0;
    }
    if (argc >= 2 && std::strcmp(argv[1], "joke") == 0) {
        std::printf("%s\n", JOKES[static_cast<size_t>(std::rand()) % 5]);
        return 0;
    }
    if (argc >= 3 && std::strcmp(argv[1], "fun") == 0) {
        std::string action(argv[2]);
        if (action == "fortune") {
            std::printf("A clean build is a rare and beautiful thing.\n");
            return 0;
        }
        if (action == "fact") {
            std::printf("The first computer bug was a literal moth in a logbook.\n");
            return 0;
        }
        if (action == "dadjoke") {
            std::printf("I'm reading a book on anti-gravity. I can't put it down.\n");
            return 0;
        }
        if (action == "coinflip") {
            std::printf("%s\n", (std::rand() % 2) ? "HEADS" : "TAILS");
            return 0;
        }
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
        if (suspect == command) {
            if (suspect != "daemon" && suspect != "help") return try_daemon(argc, argv);
            return 3;
        }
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
