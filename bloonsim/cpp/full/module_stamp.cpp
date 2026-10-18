// [C7] Build entry point of bloonsim._cfull: the unity build (fullsim.cpp, unchanged) plus the toolchain stamp.
//
// tools/build_core.py compiles this file, defining BLOONSIM_BUILD_INFO as a JSON string (compiler, flags, Python /
// numpy versions, expected ABI, sha256 of the sources, toolchain pin verdict; bloonsim/toolchain.py). The module's
// own init is renamed and wrapped, so fullsim.cpp needs no change; the stamp is _cfull.BUILD_INFO.
#define PyInit__cfull bloonsim_cfull_init_unstamped
#include "fullsim.cpp"
#undef PyInit__cfull

#ifndef BLOONSIM_BUILD_INFO
#define BLOONSIM_BUILD_INFO "{}"
#endif

PyMODINIT_FUNC PyInit__cfull(void) {
    PyObject* m = bloonsim_cfull_init_unstamped();
    if (m == nullptr) return nullptr;
    if (PyModule_AddStringConstant(m, "BUILD_INFO", BLOONSIM_BUILD_INFO) < 0) {
        Py_DECREF(m);
        return nullptr;
    }
    return m;
}
