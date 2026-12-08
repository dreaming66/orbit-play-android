# PS5 runtime adapters

These files let Rust's standard library run on the PS5 payload runtime
(ps5-payload-sdk v0.43, FreeBSD 11 ABI). They come from the PS5 AI CLI project
by the same author, where they were tested with Rust 1.95 on firmware 13.60, and
are shared under GPL-3.0-or-later. Files derived from BSD-licensed code keep
their original notices.

- `freebsd11.c`: old `stat`/`readdir` symbol versions, syscall error helper,
  thread naming, `getentropy`/`getrandom` backed by `arc4random_buf`.
- `syscalls.S` / `syscalls.link`: raw syscall trampolines for functions the
  native libc does not export.
- `fd-compat.c`: `F_DUPFD_CLOEXEC` fallback and a fork guard.
- `clock-sleep.c`: relative monotonic sleeps through `nanosleep`.
- `string-compat.c`, `explicit-bzero.c`, `backtrace-unavailable.c`: small
  missing libc functions.
