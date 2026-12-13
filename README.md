# Photo Library for Windows

Double-click **Run Photo Library.cmd** to open the app in this workspace. It uses the two libraries at `F:\MyFiles\Amazon Photos - Organized` and `F:\MyFiles\A Google Videos`. On the first launch, the catalog builds in the background. Click **Refresh library** to pick up new imports or moved files.

- **Time**, **Places**, and **People** put their main filter first. Each dropdown lists values available in that view after the filters before it. If an earlier change makes a later value unavailable, the later dropdown returns to **All**.
- **Time** shows the newest dates first. **Places** groups results by the place names in the existing folder layout. Media with missing information remain available under **Unknown year**, **Unknown month**, and **Unknown location**.
- **People** searches indexed photos and confirmed assignments. Use **Add reference photos** to give someone a name and choose one or more clear photos showing that person alone. **Include uncertain matches** expands the result set for review.
- **Unknown faces** shows suggested groups that have unnamed faces in at least 11 different photos. Each group shows up to 10 examples. Filter by year, month, or place. Double-click a face or select it and click **Assign person**. Only the selected face is named. Its tile disappears when you save. Automatic suggestions and whole-photo tags leave a face in this view until you name that face.
- Select one displayed photo and click **Assign person**. For group photos, choose a numbered face in the preview. Type a new name or choose an existing one. Saving another name for the same face replaces its previous assignment. **Whole photo** adds a manual tag without using a face to find other photos.
- **Export to folder** copies the selected results to a folder you choose outside the libraries. You can select all filtered results or use Ctrl/Shift to select individual items. The app checks SHA-256 hashes, skips exact duplicates already in the destination, and gives different files distinct names if they have the same name. The library files remain where they are.

Double-click a photo to preview it or a video to open it in the default player. The details show date and place as filed in the current folder structure. An inferred folder date is not necessarily the camera capture date.

## Source layout

- `app.py` contains the Windows interface, background jobs, thumbnails, and previews.
- `catalog.py` indexes the folder structure and handles verified copies.
- `people.py` stores named references and searches the existing SQLite face index.
- `face_engine.py` uses OpenCV YuNet and SFace to encode reference photos locally.

The app’s catalog, reference encodings, and thumbnail cache live in `work\photo_library_app_data` in this workspace or in `.data\` next to an independent copy of the source. Keep them private with your library. **Source Files** is excluded from browsing so supporting archives and duplicate exports are not mixed into the gallery. There is no upload or sign-in.

## Development setup

The workspace launcher can use the existing Codex Python runtime and dependencies. To run from a separate checkout, use 64-bit Python 3.12 and install the dependencies:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

Run `python app.py --help` for options to point at different libraries, a private data folder, the face index, and the model directory. The face models and index are independent of the source code. In this workspace the defaults are in `work\face_models` and `work\face_index.sqlite`. Time, place, and export work without the model files. People search needs the existing face index; adding reference photos also needs the models.
