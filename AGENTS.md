# Working on Photo Library

Photo Library is a local Windows desktop app built with Python, PySide6, and SQLite. See [README.md](README.md) for setup, launch commands, and the expected media folder layout.

## Source map

- `app.py` owns the gallery, navigation, filters, dialogs, and background jobs.
- `catalog.py` owns library scanning, catalog storage, filtering, and export.
- `people.py` owns references, assignments, and queries against the existing face index.
- `face_groups.py` groups recurring unnamed faces and limits their displayed examples.
- `face_engine.py` runs local face detection and encoding with OpenCV.

## Behavior to preserve

- Keep scanning and other long-running tasks off the Qt UI thread.
- Treat the source libraries as read-only. Export copies the selected media to a separate destination and skips byte-identical files.
- Preserve the `Year\Place\Date` layout and the unknown-date and unknown-location fallbacks.
- Keep individual face assignments distinct from whole-photo tags. Unknown Faces includes groups found in more than 10 distinct photos and shows at most 10 examples per group.
- Keep personal media, local databases, thumbnails, reference encodings, and model files out of Git. Use synthetic fixtures for development checks.

## Verify changes

- With the dependencies installed, run `.\.venv\Scripts\python.exe app.py --help` to check imports and arguments.
- For UI, catalog, or export changes, launch the app against disposable media roots and a separate `--data` directory. Exercise the changed flow with small fixtures.
- For face changes, use a disposable face index and matching fixture images. The repository setup does not build a face index.
- Run `git diff --check` before committing.
