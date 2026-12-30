# Third party

## Opensky
`local_commands.py` ports some command phrases from `app/commands.js` and `app/shortcuts.js` of
[Opensky](https://github.com/saadkamal/opensky). Its license:

```
MIT License

Copyright (c) 2026 Saad Kamal and Opensky contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## PixelPets and TinTin renderer artwork
`kitten/TinTin-original.html`, `kitten/TinTin-Astra-candidate.html`, and `kitten/TinTin-Astra-approved.html` retain the author attribution to PixelPets, MIT, copyright (c) 2026 JOhnsonKC201, for behaviours, coat palettes/builds and related animation ideas. Read the included verbatim notice [kitten/LICENSE-pixelpets.txt](kitten/LICENSE-pixelpets.txt). The TinTin vector drawing and rig are project-authored modifications. The dashboard's fifteen embedded thumbnails are genuine offscreen rendering of these approved coat variants. Documentation screenshots show actual dashboard sample-data fixtures.

## Separate optional dependencies/runtime
No third-party executable, icon of uncertain provenance, browser binary, provider CLI, voice model, speech model, runtime DLL, wake-word model, or downloaded weight is included in this source export. Python and npm dependencies, local models and native providers retain their own licenses and terms. The optional project-owned Nemotron adapter is source only; the separately obtained Windows CPU runtime and model are not redistributed. The source pin manifest for Voz records expected independent files, not their contents. Review dependency and model terms at their official distribution before installing them. The project's MIT license does not relicense separate components.
