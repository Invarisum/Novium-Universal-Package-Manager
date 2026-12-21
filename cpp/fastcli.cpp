// Optional native fast path for NUPM: --version, typo correction, tiny fun
// commands, plus a client for the persistent daemon. Returns 3 to tell the
// launcher to fall through to the full Python CLI. Never required to run NUPM.
#include <algorithm>
#include <cctype>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <string>
#include <vector>

#ifdef _WIN32
// windows.h defines min/max macros that collide with std::max below.
#define NOMINMAX
#include <direct.h>
#include <io.h>
#include <winsock2.h>
#include <windows.h>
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
    "add", "audit", "b", "benchmark", "bootstrap", "bored", "build", "bundle", "cache",
    "check", "ci", "clean", "completion", "config", "daemon", "dev", "dev-tools",
    "doctor", "llama",
    "download", "env", "explain", "export", "export-c-deps", "fetch", "fix",
    "fun", "git", "h", "harden", "help", "holiday", "i", "import", "index", "info",
    "init", "install", "job", "joke", "keygen", "licenses", "lint", "list",
    "lock", "manifest", "next", "new", "novium", "onboard", "outdated", "pack",
    "plugin", "profile", "prune", "publish", "quests", "quickstart", "r", "register",
    "register-cloud", "register-local", "reinstall", "remove", "repair",
    "rollback", "run", "runtime", "sbom", "search", "self-update", "serve",
    "setup", "share", "shell", "sign-index", "software", "stress", "sync",
    "t", "task", "test", "toolchain", "tree", "trust", "uninstall", "up",
    "up-self", "update", "upgrade", "vendor", "verify", "why", "why-not",
    "workspace", "x"
};

// Compact help served natively so `nupm --help` never starts Python. The full
// help (all ~90 commands) is still produced by the Python CLI via `nupm help all`.
static const char* FAST_HELP =
    "usage: nupm [-h] [--registry REGISTRY] [--version] [--quiet] [--json]\n"
    "            [--yes] [--non-interactive] [--verbose] [--explain] <command> ...\n"
    "\n"
    "Novium Universal Package Manager (NUPM) - unified package and asset manager.\n"
    "\n"
    "everyday commands:\n"
    "  init        initialize a new novium.json manifest\n"
    "  add         add and install a dependency\n"
    "  install (i) install and resolve all dependencies\n"
    "  remove      remove a dependency\n"
    "  list        list installed packages\n"
    "  setup       fresh-PC onboarding (scan + install + register)\n"
    "  build (b)   build the current project\n"
    "  run (r)     run the current project\n"
    "  test (t)    test the current project\n"
    "  help        show this help; `nupm help all` lists every command\n"
    "  fun         fun family: joke, bored, fortune, timers (`nupm fun` lists all)\n"
    "  joke        distinct jokes, never repeating\n"
    "  bored       random offline micro-quest\n"
    "  quests      daily quests, streak, EXP levels and achievements\n"
    "  next        best next command for this project\n"
    "  holiday     this week's holiday special\n"
    "\n"
    "Try: nupm quickstart        friendly first-run check\n"
    "     nupm benchmark         measure command latency on this PC\n"
    "     nupm help all          full command reference\n";

static const char* JOKES[] = {
    "Why did the function get promoted? It had excellent scope.",
    "A SQL query walks into a bar, approaches two tables and asks: 'Mind if I JOIN you?'",
    "The cache goblin filed your request under 'it just works' and lost the key.",
    "The network is reliable. The network is reliable. (citation needed)",
    "I would tell you a UDP joke, but you might not get it.",
};

// Bounded Levenshtein distance.  Returns `limit + 1` as soon as the answer
// cannot fit in the caller's budget, so typo correction never walks a full
// matrix for an obviously unrelated word.  A fixed-size stack row avoids a
// heap allocation for the common case (all NUPM command names are short).
static int bounded_distance(const std::string& a, const std::string& b, int limit) {
    if (a == b) return 0;
    if (limit < 0) return 0;
    const size_t n = a.size(), m = b.size();
    if (n > m ? n - m > static_cast<size_t>(limit)
              : m - n > static_cast<size_t>(limit))
        return limit + 1;
    const std::string* short_s = &a;
    const std::string* long_s = &b;
    if (short_s->size() > long_s->size()) std::swap(short_s, long_s);
    const size_t sl = short_s->size(), ll = long_s->size();
    if (sl == 0) return static_cast<int>(ll) <= limit ? static_cast<int>(ll) : limit + 1;

    int stack_row[128];
    std::vector<int> heap_row;
    int* row = stack_row;
    if (ll + 1 > sizeof(stack_row) / sizeof(stack_row[0])) {
        heap_row.assign(ll + 1, 0);
        row = heap_row.data();
    }
    for (size_t j = 0; j <= ll; ++j) row[j] = static_cast<int>(j);
    for (size_t i = 1; i <= sl; ++i) {
        int diagonal = row[0];
        row[0] = static_cast<int>(i);
        int row_min = row[0];
        for (size_t j = 1; j <= ll; ++j) {
            const int saved = row[j];
            const int cost = (*short_s)[i - 1] == (*long_s)[j - 1] ? 0 : 1;
            int value = row[j] + 1;
            if (row[j - 1] + 1 < value) value = row[j - 1] + 1;
            if (diagonal + cost < value) value = diagonal + cost;
            row[j] = value;
            diagonal = saved;
            if (value < row_min) row_min = value;
        }
        if (row_min > limit) return limit + 1;
    }
    return row[ll];
}

static int similarity_score(const std::string& a, const std::string& b, int* out_distance) {
    const size_t longest = std::max(a.size(), b.size());
    const int limit = static_cast<int>(longest) / 2;  // 0.5 cutoff
    const int d = bounded_distance(a, b, limit);
    if (out_distance) *out_distance = d;
    if (d > limit) return 0;
    return 100 - static_cast<int>(100.0 * d / static_cast<double>(longest));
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

static bool fd_is_tty(std::FILE* stream) {
#ifdef _WIN32
    // _isatty() reports true for the NUL device, so DEVNULL redirections
    // would look interactive. GetConsoleMode only succeeds on real
    // console handles.
    DWORD handle_id = STD_INPUT_HANDLE;
    int fd = _fileno(stream);
    if (fd == 1) handle_id = STD_OUTPUT_HANDLE;
    else if (fd == 2) handle_id = STD_ERROR_HANDLE;
    DWORD mode = 0;
    return GetConsoleMode(GetStdHandle(handle_id), &mode) != 0;
#else
    return isatty(fileno(stream)) != 0;
#endif
}

static std::string current_dir() {
    char buffer[4096];
#ifdef _WIN32
    if (_getcwd(buffer, sizeof(buffer))) return std::string(buffer);
#else
    if (getcwd(buffer, sizeof(buffer))) return std::string(buffer);
#endif
    return std::string();
}

static bool env_truthy(const char* name) {
    const char* value = std::getenv(name);
    if (!value || !*value) return false;
    std::string lowered(value);
    for (char& c : lowered) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    return lowered == "1" || lowered == "true" || lowered == "yes" || lowered == "on";
}

// Capability flags sent to the daemon (protocol v2, after the token) so it
// can reproduce this client's terminal behaviour — colour, troll jokes —
// instead of assuming "not a TTY" from its own captured streams.
static uint32_t client_flags() {
    uint32_t flags = 0;
    if (fd_is_tty(stdout)) flags |= 1;
    if (fd_is_tty(stderr)) flags |= 2;
    if (fd_is_tty(stdin)) flags |= 4;
    if (env_truthy("FORCE_COLOR")) flags |= 8;
    if (std::getenv("NO_COLOR")) flags |= 16;
    if (env_truthy("NOVIUM_TROLL")) flags |= 32;
    else if (std::getenv("NOVIUM_TROLL")) flags |= 64;  // explicit opt-out
    return flags;
}

// Returns 3 if no daemon is available; otherwise writes output and returns
// the command's exit code. `full` includes argv[0] at index 0.
static int try_daemon_args(const std::vector<std::string>& full) {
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
    // State files written by older builds may use \r\n; getline leaves the
    // trailing \r on the token, which would fail the daemon's token check.
    for (std::string* field : {&port_text, &token}) {
        while (!field->empty() && (field->back() == '\r' || field->back() == '\n'
                                   || field->back() == ' '))
            field->pop_back();
    }
    int port = std::atoi(port_text.c_str());
    int sock = static_cast<int>(socket(AF_INET, SOCK_STREAM, 0));
    if (sock < 0) {
#ifdef _WIN32
        WSACleanup();
#endif
        return 3;
    }
    // A stale state file must never make every command hang for seconds.
    // The daemon sends a 1-byte ack as soon as it has read the full
    // request, so this short timeout only bounds connect/accept/ack;
    // the response itself gets a long timeout below (first-call imports
    // and installs legitimately take seconds).
#ifdef _WIN32
    DWORD send_timeout = 2000;  // ms
    DWORD recv_timeout = 2000;  // ms, until the ack byte arrives
    setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO,
               reinterpret_cast<const char*>(&recv_timeout), sizeof(recv_timeout));
    setsockopt(sock, SOL_SOCKET, SO_SNDTIMEO,
               reinterpret_cast<const char*>(&send_timeout), sizeof(send_timeout));
#else
    struct timeval send_timeout = {2, 0};
    struct timeval recv_timeout = {2, 0};
    setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, &recv_timeout, sizeof(recv_timeout));
    setsockopt(sock, SOL_SOCKET, SO_SNDTIMEO, &send_timeout, sizeof(send_timeout));
#endif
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
    std::string payload("NUP2", 4);
    put32(payload, static_cast<uint32_t>(token.size()));
    payload += token;
    put32(payload, client_flags());
    put32(payload, static_cast<uint32_t>(full.size() - 1));
    for (size_t i = 1; i < full.size(); ++i) {
        put32(payload, static_cast<uint32_t>(full[i].size()));
        payload += full[i];
    }
    // Working directory last: the daemon must run in the client's project.
    {
        std::string cwd = current_dir();
        put32(payload, static_cast<uint32_t>(cwd.size()));
        payload += cwd;
    }
    if (send(sock, payload.data(), static_cast<int>(payload.size()), 0) < 0) {
#ifdef _WIN32
        closesocket(sock); WSACleanup();
#else
        close(sock);
#endif
        return 3;
    }
    // Wait for the daemon's ack byte (sent once the full request has been
    // read). Failure here means a dead/wedged daemon: fall back fast.
    char ack = 0;
    if (recv(sock, &ack, 1, 0) != 1 || ack != 'K') {
#ifdef _WIN32
        closesocket(sock); WSACleanup();
#else
        close(sock);
#endif
        return 3;
    }
    // Request accepted: allow each response chunk generous time. This is
    // a per-recv() timeout, so long-running commands that stream output
    // progress are unaffected; only a truly wedged daemon hits it.
#ifdef _WIN32
    DWORD long_recv_timeout = 60000;  // ms per recv()
    setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO,
               reinterpret_cast<const char*>(&long_recv_timeout),
               sizeof(long_recv_timeout));
#else
    struct timeval long_recv_timeout = {60, 0};
    setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, &long_recv_timeout,
               sizeof(long_recv_timeout));
#endif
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

static int try_daemon(int argc, char** argv) {
    std::vector<std::string> full;
    for (int i = 0; i < argc; ++i) full.emplace_back(argv[i] ? argv[i] : "");
    return try_daemon_args(full);
}

int main(int argc, char** argv) {
    if (argc >= 2 && (std::strcmp(argv[1], "--version") == 0 ||
                      std::strcmp(argv[1], "-V") == 0)) {
        std::printf("nupm %s\n", NUPM_VERSION);
        return 0;
    }
    if (argc == 2 && (std::strcmp(argv[1], "--help") == 0 ||
                      std::strcmp(argv[1], "-h") == 0)) {
        std::fputs(FAST_HELP, stdout);
        return 0;
    }
    // Only the bare `joke` form is served natively; `joke N` must delegate
    // so the Python handler can honour the count (and its 10000 cap).
    if (argc == 2 && std::strcmp(argv[1], "joke") == 0) {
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
        if (action == "magic8ball") {
            static const char* answers[] = {
                "Signs point to yes.", "Without a doubt.", "Reply hazy, try again.",
                "Ask again later.", "Very doubtful.", "Yes, definitely.",
            };
            std::printf("%s\n", answers[static_cast<size_t>(std::rand()) % 6]);
            return 0;
        }
        if (action == "quote") {
            std::printf("The best way to predict the future is to invent it.\n");
            return 0;
        }
    }
    std::string suspect;
    int suspect_index = -1;
    bool skip_value = false;
    for (int i = 1; i < argc; ++i) {
        std::string token = argv[i];
        if (skip_value) { skip_value = false; continue; }
        if (!token.empty() && token[0] == '-') {
            skip_value = token == "--registry";
            continue;
        }
        suspect = token;
        suspect_index = i;
        break;
    }
    if (suspect.empty()) {
        // Bare `nupm` (picker) falls through to Python, but a lone
        // `--advanced` is a normal help request the daemon can serve.
        for (int i = 1; i < argc; ++i) {
            if (std::strcmp(argv[i], "--advanced") == 0) return try_daemon(argc, argv);
        }
        return 3;
    }
    // Numeric picker shortcuts (nupm 1..6) are resolved by cli.main.
    if (suspect.size() == 1 && suspect[0] >= '1' && suspect[0] <= '6')
        return try_daemon(argc, argv);
    for (const char* command : COMMANDS) {
        if (suspect == command) {
            // `daemon` always runs in-process (it manages the server this
            // client talks to); everything else, including `help`,
            // delegates to the daemon.
            if (suspect == "daemon") return 3;
            return try_daemon(argc, argv);
        }
    }
    std::string best;
    int best_score = -1;
    for (const char* command : COMMANDS) {
        int score = similarity_score(suspect, command, nullptr);
        if (score > best_score) { best_score = score; best = command; }
    }
    bool close = suspect.size() > 2 && best_score >= 50;
    bool opted_out = std::getenv("NOVIUM_AGENT") || std::getenv("NOVIUM_NON_INTERACTIVE")
                     || std::getenv("NOVIUM_QUIET") || std::getenv("NOVIUM_JSON");
    for (int i = 1; i < argc && !opted_out; ++i) {
        const char* tok = argv[i];
        if (std::strcmp(tok, "--non-interactive") == 0 || std::strcmp(tok, "--json") == 0
            || std::strcmp(tok, "--quiet") == 0)
            opted_out = true;
    }
    // Machine-readable callers get the daemon's JSON error envelope, not
    // this client's human typo text.
    bool json_requested = env_truthy("NOVIUM_JSON");
    for (int i = 1; i < argc && !json_requested; ++i) {
        if (std::strcmp(argv[i], "--json") == 0) json_requested = true;
    }
    if (json_requested) return try_daemon(argc, argv);
    std::fprintf(stderr, "x nupm: error: unknown command '%s'\n", suspect.c_str());
    if (close) std::fprintf(stderr, "   Did you mean '%s'?\n", best.c_str());
    std::fprintf(stderr, "   Try: nupm %s\n", close ? best.c_str() : "help all");
    // Troll line, mirroring the Python error path: interactive TTY (or an
    // explicit NOVIUM_TROLL opt-in), never for quiet/json/agent runs.
    bool troll_opt_out = std::getenv("NOVIUM_TROLL") && !env_truthy("NOVIUM_TROLL");
    if (!opted_out && !troll_opt_out
        && (fd_is_tty(stderr) || env_truthy("NOVIUM_TROLL"))) {
        std::fprintf(stderr, "  (%s)\n",
                     JOKES[static_cast<size_t>(std::rand()) % 5]);
    }
    // Interactive typo correction: only this client owns the user's TTY
    // (the daemon cannot prompt through the socket), so offer to run the
    // corrected command here and delegate the corrected argv.
    if (close && !opted_out && suspect_index >= 1 && fd_is_tty(stdin)) {
        std::fprintf(stderr, "Run 'nupm %s' instead? [Y/n] ", best.c_str());
        std::fflush(stderr);
        char answer[128];
        if (std::fgets(answer, sizeof(answer), stdin) != nullptr) {
            std::string text(answer);
            while (!text.empty() && (text.back() == '\n' || text.back() == '\r'
                                     || text.back() == ' ' || text.back() == '\t'))
                text.pop_back();
            for (char& c : text) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
            if (text.empty() || text == "y" || text == "yes") {
                std::vector<std::string> corrected;
                for (int i = 0; i < argc; ++i)
                    corrected.emplace_back(i == suspect_index ? best : (argv[i] ? argv[i] : ""));
                int rc = try_daemon_args(corrected);
                if (rc != 3) return rc;
                return 3;  // daemon unavailable: Python fallback re-prompts
            }
        }
    }
    return 2;
}
