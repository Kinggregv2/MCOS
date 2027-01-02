/*
 * SPDX-License-Identifier: GPL-3.0-or-later
 * MC-OS: in the file manager and on the desktop, a file that goes away is overwritten first, so it
 * can't be brought back: when the Trash is emptied, when something is deleted, and when something is
 * moved to another drive (a move between drives is a copy, and then deleting the original).
 *
 * Loaded (LD_PRELOAD) into Dolphin (packages/dolphin), the desktop (plasma-plasmashell.service.d)
 * and KDE's file workers, which those start. All of them end up at unlink(), for any way of
 * deleting or moving. In any other program it does nothing and takes itself out of the
 * environment, so programs started from the desktop aren't touched.
 *
 * Overwriting only reaches the old data where the drive keeps a file in place: ext4, FAT, exFAT,
 * NTFS, and btrfs files without copy-on-write, which MC OS Setup turns off for the home folder. An
 * SSD writes to fresh cells anyway, so it's told which space is free (TRIM) as well:
 * mcos-trim-freed does that a few seconds later.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <linux/fs.h>
#include <linux/magic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/random.h>
#include <sys/stat.h>
#include <sys/vfs.h>
#include <unistd.h>

#define CHUNK (1 << 20)

static int active;

__attribute__((constructor)) static void start(void)
{
    static const char *const names[] = {"dolphin", "plasmashell", "kioworker", "kioclient", "ktrash6", NULL};
    char exe[PATH_MAX];
    ssize_t n = readlink("/proc/self/exe", exe, sizeof exe - 1);
    if (n > 0) {
        exe[n] = 0;
        const char *name = strrchr(exe, '/');
        for (int i = 0; name && names[i]; i++)
            if (!strcmp(name + 1, names[i]))
                active = 1;
    }
    if (!active)
        unsetenv("LD_PRELOAD");
}

/* 1: writing over the file replaces its old data; 0: it can't be; -1: not on a drive at all */
static int in_place(int fd)
{
    struct statfs fs;
    if (fstatfs(fd, &fs) != 0)
        return 0;
    switch ((unsigned int)fs.f_type) {
    case TMPFS_MAGIC:
    case RAMFS_MAGIC:
        return -1;
    case BTRFS_SUPER_MAGIC: {
        int flags = 0;
        return ioctl(fd, FS_IOC_GETFLAGS, &flags) == 0 && (flags & FS_NOCOW_FL);
    }
    case 0x2FC12FC1: /* ZFS */
    case 0xF2F52010: /* F2FS */
    case 0xCA451A4E: /* bcachefs */
        return 0;
    }
    return 1;
}

static void overwrite(int fd, off_t size)
{
    struct stat st;
    off_t block = fstat(fd, &st) == 0 && st.st_blksize > 0 ? st.st_blksize : 4096;
    char *buf = malloc(CHUNK);
    if (!buf)
        return;
    off_t pos = 0;
    while (pos < size) {
        off_t from = lseek(fd, pos, SEEK_DATA), to;
        if (from < 0) {
            if (errno == ENXIO) /* only a hole is left */
                break;
            from = pos;
            to = size;
        } else {
            to = lseek(fd, from, SEEK_HOLE);
            if (to < 0 || to > size)
                to = size;
        }
        if (to <= from)
            break;
        pos = to;
        if (to == size) /* to the end of its last block */
            to = (size + block - 1) / block * block;
        while (from < to) {
            size_t want = to - from < CHUNK ? (size_t)(to - from) : CHUNK;
            for (size_t got = 0; got < want;) {
                ssize_t r = getrandom(buf + got, want - got, 0);
                if (r > 0)
                    got += r;
                else if (errno != EINTR)
                    break;
            }
            ssize_t n = pwrite(fd, buf, want, from);
            if (n < 0 && errno == EINTR)
                continue;
            if (n <= 0)
                goto out;
            from += n;
        }
    }
out:
    free(buf);
    /* it has to be on the drive before the file goes, or it'd never be written at all */
    if (sync_file_range(fd, 0, 0, SYNC_FILE_RANGE_WAIT_BEFORE | SYNC_FILE_RANGE_WRITE | SYNC_FILE_RANGE_WAIT_AFTER) != 0)
        fdatasync(fd);
}

/* the drive this was on has freed space: mcos-trim-freed (mcos-trim-freed.path) looks after it */
static void note_drive(int fd)
{
    const char *run = getenv("XDG_RUNTIME_DIR");
    char link[64], path[PATH_MAX], list[PATH_MAX];
    if (!run || snprintf(list, sizeof list, "%s/mcos-trim-freed.list", run) >= (int)sizeof list)
        return;
    snprintf(link, sizeof link, "/proc/self/fd/%d", fd);
    ssize_t n = readlink(link, path, sizeof path - 1);
    if (n <= 0 || path[0] != '/')
        return;
    path[n] = 0;
    /* up to where its drive is mounted */
    struct stat st;
    if (fstat(fd, &st) != 0)
        return;
    dev_t dev = st.st_dev;
    char best[PATH_MAX] = "/";
    for (char *s; (s = strrchr(path, '/')) != NULL;) {
        *s = 0;
        const char *dir = *path ? path : "/";
        if (stat(dir, &st) != 0 || st.st_dev != dev)
            break;
        snprintf(best, sizeof best, "%s", dir);
        if (!*path)
            break;
    }
    static __thread char last[PATH_MAX];
    if (!strcmp(last, best) && access(list, F_OK) == 0) {
        utimensat(AT_FDCWD, list, NULL, 0);
        return;
    }
    snprintf(last, sizeof last, "%s", best);
    if (strchr(best, '\n'))
        return;
    int out = open(list, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC | O_NOFOLLOW, 0600);
    if (out < 0)
        return;
    char line[PATH_MAX + 1];
    int len = snprintf(line, sizeof line, "%s\n", best);
    if (write(out, line, len) != len) { /* (then there's no TRIM until the weekly one) */
    }
    close(out);
}

static void erase(int dir, const char *path)
{
    int saved = errno;
    struct stat st;
    if (!path || fstatat(dir, path, &st, AT_SYMLINK_NOFOLLOW) != 0 || !S_ISREG(st.st_mode) ||
        st.st_nlink != 1 || st.st_size == 0)
        goto done; /* (with another name left, the file stays) */
    int fd = openat(dir, path, O_RDWR | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK);
    if (fd < 0 && errno == EACCES && st.st_uid == geteuid() &&
        fchmodat(dir, path, (st.st_mode & 07777) | S_IRUSR | S_IWUSR, 0) == 0) /* read-only, the user's own */
        fd = openat(dir, path, O_RDWR | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK);
    if (fd < 0)
        goto done;
    int where = in_place(fd);
    if (where == 1)
        overwrite(fd, st.st_size);
    if (where >= 0)
        note_drive(fd);
    close(fd);
done:
    errno = saved;
}

/* Only what will really go is overwritten: its folder has to allow taking it out. */
static int can_go(int dir, const char *path)
{
    char parent[PATH_MAX];
    if (!path || snprintf(parent, sizeof parent, "%s", path) >= (int)sizeof parent)
        return 0;
    char *s = strrchr(parent, '/');
    if (!s)
        strcpy(parent, ".");
    else if (s == parent)
        s[1] = 0;
    else
        *s = 0;
    struct stat folder, file;
    int saved = errno;
    int ok = faccessat(dir, parent, W_OK | X_OK, AT_EACCESS) == 0 && fstatat(dir, parent, &folder, 0) == 0 &&
             fstatat(dir, path, &file, AT_SYMLINK_NOFOLLOW) == 0 &&
             (!(folder.st_mode & S_ISVTX) || geteuid() == 0 || geteuid() == file.st_uid || geteuid() == folder.st_uid);
    errno = saved;
    return ok;
}

int unlink(const char *path)
{
    static int (*next)(const char *);
    if (!next)
        next = (int (*)(const char *))dlsym(RTLD_NEXT, "unlink");
    if (active && can_go(AT_FDCWD, path))
        erase(AT_FDCWD, path);
    return next(path);
}

int unlinkat(int dir, const char *path, int flags)
{
    static int (*next)(int, const char *, int);
    if (!next)
        next = (int (*)(int, const char *, int))dlsym(RTLD_NEXT, "unlinkat");
    if (active && !(flags & AT_REMOVEDIR) && can_go(dir, path))
        erase(dir, path);
    return next(dir, path, flags);
}

int remove(const char *path)
{
    static int (*next)(const char *);
    if (!next)
        next = (int (*)(const char *))dlsym(RTLD_NEXT, "remove");
    if (active && can_go(AT_FDCWD, path))
        erase(AT_FDCWD, path);
    return next(path);
}
