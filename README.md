# YToMP3

Aplicativo Windows e Android para baixar o áudio de vídeos próprios ou autorizados do YouTube e converter para MP3, com processamento local e interface compartilhada.

## Recursos

- Escolha da pasta de destino.
- Download e conversão local usando `yt-dlp` + FFmpeg.
- Atualização automática do `yt-dlp` ao abrir o aplicativo Windows.
- Android: pasta pelo seletor do sistema, conversão local e serviço com notificação.
- APK Android ARM64 de teste gerado pela CI, sem baixar SDKs no servidor de desenvolvimento.
- Instalador Windows NSIS gerado automaticamente a cada push na `main`.

## Desenvolvimento

```bash
npm install
npm test
npm run build:ui
npm run tauri:dev
```

O instalador é publicado como artefato do GitHub Actions. A versão vem do `package.json` e do `src-tauri/tauri.conf.json`.

Para arquitetura, build, instalação do APK de teste e validação em aparelho, consulte [Android](docs/ANDROID.md). O APK debug não substitui uma release assinada de produção.
