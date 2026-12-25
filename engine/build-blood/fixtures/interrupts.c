// A library that is loaded into a program and fails every other read, pread and write of each of its threads with EINTR, the first among them, as a signal that comes in the middle of the call does. A write of one byte, which wakes another thread and never waits for room, is not failed. The programs that the program starts are left alone, and find AMS_BUILD_TEST_INTERRUPTS set.
#include <errno.h>
#include <stdlib.h>
#include <sys/types.h>
#include <unistd.h>

static _Thread_local unsigned calls;

static int interrupted(void) {
    if (calls++ % 2) return 0;
    errno = EINTR;
    return 1;
}

__attribute__((constructor)) static void leave_children_alone(void) {
    unsetenv("DYLD_INSERT_LIBRARIES");
    unsetenv("LD_PRELOAD");
    setenv("AMS_BUILD_TEST_INTERRUPTS", "yes", 1);
}

#ifdef __APPLE__

static ssize_t some_read(int fd, void *to, size_t size) { return interrupted() ? -1 : read(fd, to, size); }
static ssize_t some_pread(int fd, void *to, size_t size, off_t from) { return interrupted() ? -1 : pread(fd, to, size, from); }
static ssize_t some_write(int fd, const void *bytes, size_t size) { return size > 1 && interrupted() ? -1 : write(fd, bytes, size); }

__attribute__((used, section("__DATA,__interpose"))) static const struct { const void *ours, *theirs; } pairs[] = {
    {(const void *)some_read, (const void *)read},
    {(const void *)some_pread, (const void *)pread},
    {(const void *)some_write, (const void *)write},
};
#else
#include <sys/syscall.h>

long syscall(long number, ...);

ssize_t read(int fd, void *to, size_t size) { return interrupted() ? -1 : syscall(SYS_read, fd, to, size); }
ssize_t pread(int fd, void *to, size_t size, off_t from) { return interrupted() ? -1 : syscall(SYS_pread64, fd, to, size, from); }
ssize_t write(int fd, const void *bytes, size_t size) { return size > 1 && interrupted() ? -1 : syscall(SYS_write, fd, bytes, size); }
#endif
