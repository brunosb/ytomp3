import { useEffect, useRef, useState } from 'react'
import { Download, FolderOpen, Link, LoaderCircle, Settings2 } from 'lucide-react'
import logoUrl from './assets/logo.jpg'
import { downloadClient } from './platform'
import { ThirdPartyNotices } from './ThirdPartyNotices'
import { folderDisplayName, type DownloadStatus } from './download-client'

const initialStatus: DownloadStatus = {
  state: 'idle', message: 'Cole um link do YouTube para começar.', progress: null,
}

export function App() {
  const [url, setUrl] = useState('')
  const [folder, setFolder] = useState('')
  const [status, setStatus] = useState<DownloadStatus>(initialStatus)
  const [ready, setReady] = useState(false)
  const [statusError, setStatusError] = useState('')
  const [folderError, setFolderError] = useState('')
  const [statusUnknown, setStatusUnknown] = useState(downloadClient.mobile)
  const [checkingStatus, setCheckingStatus] = useState(false)
  const [startingDownload, setStartingDownload] = useState(false)
  const refreshStatus = useRef<() => void>(() => {})
  const busy = statusUnknown || status.state === 'downloading'
  const busyRef = useRef(busy)
  busyRef.current = busy
  const pickerOpen = useRef(false)
  const [pickingFolder, setPickingFolder] = useState(false)
  const controlsDisabled = busy || pickingFolder || !ready

  useEffect(() => {
    let active = true
    const folderRequest = downloadClient.getFolder()
      .then(savedFolder => { if (active) setFolder(savedFolder) })
      .catch(error => { if (active) setFolderError(String(error)) })
    const statusRequest = downloadClient.getStatus()
      .then(savedStatus => {
        if (!active) return
        setStatus(savedStatus)
        setStatusUnknown(false)
      })
      .catch(error => { if (active) setStatusError(String(error)) })
    Promise.all([folderRequest, statusRequest])
      .finally(() => { if (active) setReady(true) })
    return () => { active = false }
  }, [])

  useEffect(() => {
    if (!downloadClient.mobile || !busy || !ready || startingDownload) return
    let active = true
    let timer: ReturnType<typeof setTimeout>
    let failures = 0
    let inFlight = false
    async function refresh() {
      if (!active || inFlight) return
      inFlight = true
      clearTimeout(timer)
      setCheckingStatus(true)
      try {
        const next = await downloadClient.getStatus()
        if (!active) return
        failures = 0
        setStatusError('')
        setStatusUnknown(false)
        setStatus(next)
        if (next.state === 'done') setUrl('')
        if (next.state === 'downloading') timer = setTimeout(refresh, 1000)
      } catch (error) {
        if (!active) return
        setStatusError(String(error))
        timer = setTimeout(refresh, Math.min(1000 * 2 ** failures++, 8000))
      } finally {
        inFlight = false
        if (active) setCheckingStatus(false)
      }
    }
    refreshStatus.current = () => {
      if (inFlight) return
      failures = 0
      void refresh()
    }
    timer = setTimeout(refresh, 500)
    return () => { active = false; clearTimeout(timer); refreshStatus.current = () => {} }
  }, [busy, ready, startingDownload])

  async function chooseFolder() {
    if (busyRef.current || pickerOpen.current || !ready) return
    pickerOpen.current = true
    setPickingFolder(true)
    try {
      const selected = await downloadClient.chooseFolder()
      if (selected) {
        setFolder(selected)
        setFolderError('')
        if (!busyRef.current) setStatus({ state: 'idle', message: 'Pasta de download atualizada.', progress: null })
      }
    } catch (error) {
      setFolderError(String(error))
    } finally {
      pickerOpen.current = false
      setPickingFolder(false)
    }
  }

  async function download() {
    if (busyRef.current || pickerOpen.current || !ready) return
    if (!url.trim()) return setStatus({ state: 'error', message: 'Informe um link do YouTube.', progress: null })
    if (!folder) return setStatus({ state: 'error', message: 'Escolha uma pasta para salvar os arquivos.', progress: null })
    busyRef.current = true
    setStartingDownload(true)
    setStatus({ state: 'downloading', message: 'Baixando e convertendo para MP3...', progress: null })
    try {
      const next = await downloadClient.download(url, folder)
      setStatus(next)
      if (next.state === 'done') setUrl('')
    } catch (error) {
      if (downloadClient.mobile) {
        // A lost IPC reply does not prove that the foreground service failed to start.
        setStatusUnknown(true)
        setStatusError(String(error))
      } else {
        setStatus({ state: 'error', message: String(error), progress: null })
      }
    } finally {
      setStartingDownload(false)
    }
  }

  return <main className="shell">
    <header><div className="brand"><img className="logo-image" src={logoUrl} alt=""/><span>YToMP3</span></div><button className="icon-button" onClick={chooseFolder} disabled={controlsDisabled} aria-label="Configurar pasta" title="Configurar pasta"><Settings2 size={19}/></button></header>
    <section className="hero"><div className="eyebrow">YOUTUBE → MP3</div><h1>Seu áudio,<br/><em>do seu jeito.</em></h1><p>Baixe o áudio dos seus vídeos em MP3, sem complicação.</p></section>
    <section className="card" aria-busy={busy}>
      <label className="field-label" htmlFor="video-url"><Link size={16}/> LINK DO VÍDEO</label>
      <input id="video-url" type="url" inputMode="url" autoCapitalize="none" autoCorrect="off" spellCheck={false} value={url} onChange={e => setUrl(e.target.value)} onKeyDown={e => e.key === 'Enter' && download()} placeholder="https://www.youtube.com/watch?v=..." disabled={controlsDisabled} />
      <button className="download" onClick={download} disabled={controlsDisabled}>{busy ? <LoaderCircle className="spin" size={18}/> : <Download size={18}/>} {busy ? 'CONVERTENDO...' : 'BAIXAR MP3'}</button>
      {busy && status.progress !== null && <progress className="download-progress" max={100} value={status.progress} aria-label="Progresso do download"/>}
      <div className="folder-row"><div className="folder-info"><div className="field-label"><FolderOpen size={16}/> SALVAR EM</div><div className="folder-path" title={folder}>{folder ? folderDisplayName(folder, downloadClient.mobile) : 'Nenhuma pasta selecionada'}</div></div><button className="secondary" onClick={chooseFolder} disabled={controlsDisabled}>ALTERAR</button></div>
    </section>
    <div className={`status ${status.state}`} role="status" aria-live="polite"><span className="dot"/>{ready ? status.message : 'Carregando configurações...'}</div>
    {statusError && <div className="status error" role="alert"><span>Não foi possível verificar o serviço. Os controles continuam bloqueados até confirmar o estado. {statusError}</span><button className="secondary status-retry" onClick={() => refreshStatus.current()} disabled={checkingStatus}>VERIFICAR ESTADO</button></div>}
    {folderError && <div className="status error" role="alert">Não foi possível acessar a pasta. {folderError}</div>}
    <footer>YToMP3 <span>•</span> simples, rápido e local{downloadClient.mobile && <ThirdPartyNotices/>}</footer>
  </main>
}
