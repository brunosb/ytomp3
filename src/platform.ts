import { invoke } from '@tauri-apps/api/core'
import { open } from '@tauri-apps/plugin-dialog'
import { createDownloadClient } from './download-client'

export const downloadClient = createDownloadClient(
  typeof navigator !== 'undefined' && /Android/i.test(navigator.userAgent) ? 'android' : 'desktop',
  {
    invoke,
    chooseDesktopFolder: () => open({ directory: true, multiple: false, title: 'Escolha a pasta dos downloads' }),
  },
)
