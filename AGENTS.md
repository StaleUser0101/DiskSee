# DiskSee development

- Use Python and Textual for the Linux terminal interface. Keep the console command `disksee` and the package under `src/disksee/`.
- Keep filesystem traversal separate from Textual widgets and from the Omarchy theme adapter. Test filesystem behavior with temporary directory fixtures.
- Keep DiskSee strictly read-only and focused on local disk usage. File and directory deletion, search, and network storage support are outside the project's scope.
- Keep the README and the Keyboard Shortcuts modal in sync with the interface's keyboard bindings.
- Read Omarchy's applied palette without writing desktop settings. Support custom themes through the applied palette and provide a built-in fallback when theme data is unavailable or invalid.
- Keep personal usernames, absolute home paths, local configuration, and credentials out of tracked files. Use relative paths or documented XDG locations.
- Maintain MIT package metadata. Confirm the copyright holder before adding the license notice.
