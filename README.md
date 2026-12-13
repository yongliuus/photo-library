# Photo Library for Windows

Browse a local photo and video collection by time, place, or person. The app runs on Windows and stores its catalog on your computer.

## Setup

From the repository folder, use 64-bit Python 3.12 to install the dependencies:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Double-click **Run Photo Library.cmd** to use the default library paths, `F:\MyFiles\Amazon Photos - Organized` and `F:\MyFiles\A Google Videos`. To use different folders, launch from PowerShell:

```powershell
.\.venv\Scripts\python.exe app.py --photos "D:\Libraries\Photos" --videos "D:\Libraries\Videos"
```

Use `Year\Place\Date` under each library root, for example `2024\Boston\2024-06-15\IMG_001.jpg`. The catalog builds in the background. Click **Refresh library** after importing or moving files.

## Browse and export

- **Time**, **Places**, and **People** put their main filter first. Each dropdown lists values available in that view after the filters before it. If an earlier change makes a later value unavailable, the later dropdown returns to **All**.
- **Time** shows the newest dates first. **Places** groups results by the place names in the existing folder layout. Media with missing information remain available under **Unknown year**, **Unknown month**, and **Unknown location**.
- **People** searches indexed photos and confirmed assignments. Use **Add reference photos** to give someone a name and choose one or more clear photos showing that person alone. **Include uncertain matches** expands the result set for review.
- **Unknown faces** shows suggested groups that have unnamed faces in at least 11 different photos. Each group shows up to 10 examples. Filter by year, month, or place. Double-click a face or select it and click **Assign person**. Only the selected face is named. Its tile disappears when you save. Automatic suggestions and whole-photo tags leave a face in this view until you name that face.
- Select one displayed photo and click **Assign person**. For group photos, choose a numbered face in the preview. Type a new name or choose an existing one. Saving another name for the same face replaces its previous assignment. **Whole photo** adds a manual tag without using a face to find other photos.
- **Export to folder** copies the selected results to a folder you choose outside the libraries. You can select all filtered results or use Ctrl/Shift to select individual items. The app checks SHA-256 hashes, skips exact duplicates already in the destination, and gives different files distinct names if they have the same name. The library files remain where they are.

Double-click a photo to preview it or a video to open it in the default player. The details show date and place as filed in the current folder structure. An inferred folder date is not necessarily the camera capture date.

## Face index and local data

Time, place, and export work without face models. People search and Unknown Faces use an existing compatible SQLite face index. Adding reference photos uses OpenCV's `yunet.onnx` and `sface.onnx` models. The index and models are separate from the source code. Pass them with `--faces` and `--models`:

```powershell
.\.venv\Scripts\python.exe app.py --photos "D:\Libraries\Photos" --videos "D:\Libraries\Videos" --faces "D:\Private\face_index.sqlite" --models "D:\Private\face_models"
```

Run `.\.venv\Scripts\python.exe app.py --help` for all public options, including `--data` for setting the catalog and cache directory. An independent checkout uses `.data\` by default. In the original workspace, app data lives in `work\photo_library_app_data`, with the face index and model defaults under `work\`. Keep the catalog, thumbnail cache, and reference encodings private. The app skips the top-level **Source Files** folder when scanning the libraries.

## Source layout

- `app.py` contains the Windows interface, background jobs, thumbnails, and previews.
- `catalog.py` indexes the folder structure and handles verified copies.
- `people.py` stores named references and searches the existing SQLite face index.
- `face_groups.py` groups recurring unnamed faces and selects examples for review.
- `face_engine.py` uses OpenCV YuNet and SFace to encode reference photos locally.

See [AGENTS.md](AGENTS.md) for development and verification guidance.
