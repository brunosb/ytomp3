import notice from '../src-tauri/plugins/tauri-plugin-mobile-download/android/src/main/assets/mobile-download-licenses/NOTICE.md?raw'
import gpl3 from '../src-tauri/plugins/tauri-plugin-mobile-download/android/src/main/assets/mobile-download-licenses/GPL-3.0.txt?raw'
import gpl2 from '../src-tauri/plugins/tauri-plugin-mobile-download/android/src/main/assets/mobile-download-licenses/GPL-2.0.txt?raw'
import lgpl from '../src-tauri/plugins/tauri-plugin-mobile-download/android/src/main/assets/mobile-download-licenses/LGPL-2.1.txt?raw'
import python from '../src-tauri/plugins/tauri-plugin-mobile-download/android/src/main/assets/mobile-download-licenses/Python-PSF.txt?raw'
import quickjs from '../src-tauri/plugins/tauri-plugin-mobile-download/android/src/main/assets/mobile-download-licenses/QuickJS-MIT.txt?raw'
import ytdlp from '../src-tauri/plugins/tauri-plugin-mobile-download/android/src/main/assets/mobile-download-licenses/yt-dlp-Unlicense.txt?raw'
import ejs from '../src-tauri/plugins/tauri-plugin-mobile-download/android/src/main/assets/mobile-download-licenses/EJS-Unlicense.txt?raw'
import astring from '../src-tauri/plugins/tauri-plugin-mobile-download/android/src/main/assets/mobile-download-licenses/Astring-MIT.txt?raw'
import meriyah from '../src-tauri/plugins/tauri-plugin-mobile-download/android/src/main/assets/mobile-download-licenses/Meriyah-ISC.txt?raw'
import apache from '../src-tauri/plugins/tauri-plugin-mobile-download/android/src/main/assets/mobile-download-licenses/Apache-2.0.txt?raw'

const licenses: [string, string][] = [
  ['Avisos e versões dos componentes', notice],
  ['youtubedl-android — GPL 3', gpl3],
  ['FFmpeg — GPL 2', gpl2],
  ['FFmpeg — LGPL 2.1', lgpl],
  ['Python', python],
  ['QuickJS', quickjs],
  ['yt-dlp', ytdlp],
  ['yt-dlp EJS', ejs],
  ['Astring', astring],
  ['Meriyah', meriyah],
  ['AndroidX e componentes Apache 2.0', apache],
]

export function ThirdPartyNotices() {
  return <details className="licenses">
    <summary>Licenças dos componentes</summary>
    <p>Informações locais dos componentes Android. Os avisos abaixo não substituem a revisão dos componentes da versão distribuída.</p>
    {licenses.map(([title, text]) => <details key={title}>
      <summary>{title}</summary>
      <pre>{text}</pre>
    </details>)}
  </details>
}
