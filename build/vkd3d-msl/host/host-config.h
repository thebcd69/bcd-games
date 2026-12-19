/* Host spike: what vkd3d's configure would find on macOS / iOS with clang. */
#define HAVE_BUILTIN_CLZ 1
#define HAVE_BUILTIN_CTZ 1
#define HAVE_BUILTIN_ADD_OVERFLOW 1
#define HAVE_SYNC_ADD_AND_FETCH 1
#define HAVE_SYNC_BOOL_COMPARE_AND_SWAP 1
#define HAVE_ATOMIC_EXCHANGE_N 1
#define HAVE_DLFCN_H 1
#define HAVE_PTHREAD_H 1
#define HAVE_STRTOF_L 1
#undef HAVE__STRTOF_L
#undef HAVE__STRTOD_L
#include <xlocale.h>
