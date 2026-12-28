export type DownloadState = 'idle' | 'downloading' | 'done' | 'error'
export type DownloadStatus = {
  state: DownloadState
  message: string
  progress: number | null
}

export function folderDisplayName(folder: string, mobile: boolean): string {
  if (!mobile) return folder
  const label = folder.split('/').pop() || folder
  try { return decodeURIComponent(label) } catch { return label }
}

type NativePorts = {
  invoke: <T>(command: string, args?: Record<string, unknown>) => Promise<T>
  chooseDesktopFolder: () => Promise<string | string[] | null>
}

export function createDownloadClient(platform: 'android' | 'desktop', ports: NativePorts) {
  const mobile = platform === 'android'
  const command = (name: string) => mobile ? `plugin:mobile-download|${name}` : name
  return {
    mobile,
    getFolder: () => ports.invoke<string>(command('get_download_folder')),
    async getStatus(): Promise<DownloadStatus> {
      if (!mobile) return { state: 'idle', message: 'Cole um link do YouTube para começar.', progress: null }
      const status = await ports.invoke<DownloadStatus>(command('get_download_status'))
      if (!status || !['idle', 'downloading', 'done', 'error'].includes(status.state)
        || typeof status.message !== 'string'
        || (status.progress !== null && (typeof status.progress !== 'number' || !Number.isFinite(status.progress)))) {
        throw new Error('Não foi possível consultar o estado do download.')
      }
      return { ...status, progress: status.progress === null ? null : Math.max(0, Math.min(100, status.progress)) }
    },
    async download(url: string, outputDir: string): Promise<DownloadStatus> {
      let parsed: URL
      try { parsed = new URL(url.trim()) } catch { throw new Error('Informe uma URL válida do YouTube.') }
      if (!['http:', 'https:'].includes(parsed.protocol)
        || !['youtube.com', 'www.youtube.com', 'm.youtube.com', 'youtu.be'].includes(parsed.hostname)
        || parsed.username || parsed.password || parsed.port) {
        throw new Error('Informe uma URL válida do YouTube.')
      }
      if (!outputDir.trim()) throw new Error('Escolha uma pasta para salvar os arquivos.')
      const response = await ports.invoke<unknown>(command('download_mp3'), { url: url.trim(), outputDir })
      return mobile
        ? { state: 'downloading', message: 'Baixando e convertendo para MP3...', progress: null }
        : {
          state: 'done',
          message: typeof response === 'string' && response.trim()
            ? response
            : 'Tudo pronto! O MP3 foi salvo na pasta escolhida.',
          progress: null,
        }
    },
    async chooseFolder(): Promise<string | null> {
      if (mobile) return ports.invoke<string | null>(command('choose_download_folder'))
      const selected = await ports.chooseDesktopFolder()
      if (typeof selected !== 'string') return null
      await ports.invoke('set_download_folder', { path: selected })
      return selected
    },
  }
}
