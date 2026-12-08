"""Target names and build options shared by the command line and compiler."""

WINDOWS = "x86_64-windows"
LINUX = "x86_64-linux"
LINUX_ARM64 = "aarch64-linux"
LINUX_TARGETS = (LINUX, LINUX_ARM64)
TARGETS = (WINDOWS, *LINUX_TARGETS)
PROJECT_TARGETS = ("vm", "ir", "c", "cpp-adapter", "native", *TARGETS)
CPP_STANDARDS = ("17", "20", "23")
NATIVE_SANITIZERS = ("address", "undefined")
LINUX_LIBCS = ("glibc", "musl")
OPT_LEVELS = ("0", "1", "2", "3", "s")
