/**
 * @file novium_pkg_abi.h
 * @brief Novium Universal Package Manager (NUPM) C ABI Header.
 *
 * Implements the 7th pillar of Novium Runtime (Pkg). Compatible with
 * Novium Runtime's include/novium_runtime_abi.h contracts.
 */

#ifndef NOVIUM_PKG_ABI_H
#define NOVIUM_PKG_ABI_H

#include <stdint.h>
#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

#if defined(_WIN32) || defined(__CYGWIN__)
  #ifdef NOVIUM_BUILD_SHARED
    #define NOVIUM_PKG_EXPORT __declspec(dllexport)
  #else
    #define NOVIUM_PKG_EXPORT
  #endif
#else
  #define NOVIUM_PKG_EXPORT __attribute__((visibility("default")))
#endif

/* Return codes matching libnovium_runtime status */
#define NOVIUM_PKG_OK              0
#define NOVIUM_PKG_ERR_GENERIC    -1
#define NOVIUM_PKG_ERR_NOT_FOUND  -2
#define NOVIUM_PKG_ERR_CONFLICT   -3
#define NOVIUM_PKG_ERR_CHECKSUM   -4
#define NOVIUM_PKG_ERR_SECURITY   -5
#define NOVIUM_PKG_ERR_INVALID_ARG -6

/**
 * @brief Install a package and resolve all dependencies.
 * @param name Package name or prefixed name (e.g., "core", "cabi:runtime", "model:gemma")
 * @param version_req SemVer constraint (e.g., "^1.0.0", "latest", or NULL for default)
 * @param project_dir Target project root containing novium.json
 * @return 0 on success, negative error code on failure.
 */
NOVIUM_PKG_EXPORT int32_t novium_pkg_install(
    const char* name,
    const char* version_req,
    const char* project_dir
);

/**
 * @brief List installed and cached packages into a JSON buffer.
 * @param out_json Buffer to receive JSON string
 * @param cap Capacity of buffer in bytes
 * @return Bytes written or negative on error.
 */
NOVIUM_PKG_EXPORT int32_t novium_pkg_list(
    char* out_json,
    size_t cap
);

/**
 * @brief Search packages in configured registries and local cache.
 * @param query Search keyword
 * @param out_json Buffer to receive JSON result array
 * @param cap Capacity of buffer in bytes
 * @return Bytes written or negative on error.
 */
NOVIUM_PKG_EXPORT int32_t novium_pkg_search(
    const char* query,
    char* out_json,
    size_t cap
);

/**
 * @brief Retrieve detailed metadata and manifest for a package.
 * @param name Package name
 * @param out_json Buffer to receive manifest JSON
 * @param cap Capacity of buffer in bytes
 * @return Bytes written or negative on error.
 */
NOVIUM_PKG_EXPORT int32_t novium_pkg_info(
    const char* name,
    char* out_json,
    size_t cap
);

/**
 * @brief Package and publish project to local cache or registry.
 * @param project_dir Project directory with novium.json
 * @param version Version override string (or NULL to use manifest version)
 * @return 0 on success, negative on error.
 */
NOVIUM_PKG_EXPORT int32_t novium_pkg_publish(
    const char* project_dir,
    const char* version
);

/**
 * @brief Verify lockfile coherence and installed packages.
 * @param project_dir Project directory with novium.json + novium.lock.json
 * @return NOVIUM_PKG_OK when coherent, NOVIUM_PKG_ERR_NOT_FOUND when no
 *         lockfile exists, NOVIUM_PKG_ERR_CHECKSUM when entries are bad.
 */
NOVIUM_PKG_EXPORT int32_t novium_pkg_verify(
    const char* project_dir
);

#ifdef __cplusplus
}
#endif

#endif /* NOVIUM_PKG_ABI_H */
