/* Cap KNOSSOS's focused render loop (Viewer::run re-arms a 10 ms QTimer and
 * repaints every viewport each tick). Under software GL that busy loop starves
 * the event loop, so accessibility calls wait ~0.1 s each. Only the 10 ms
 * interval is changed (to 40 ms, or KNOSSOS_FRAME_INTERVAL_MS); every other
 * timer is untouched. Built by runtime/tools/provision_knossos_runtime.sh. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdlib.h>

typedef void (*start_fn)(void *self, int msec);
static start_fn real_start;
static int capped_ms = 40;

__attribute__((constructor)) static void init(void) {
    const char *value = getenv("KNOSSOS_FRAME_INTERVAL_MS");
    if (value && atoi(value) > 0)
        capped_ms = atoi(value);
    real_start = (start_fn)dlvsym(RTLD_NEXT, "_ZN6QTimer5startEi", "Qt_5");
}

void _ZN6QTimer5startEi(void *self, int msec) {
    if (msec == 10)
        msec = capped_ms;
    real_start(self, msec);
}
