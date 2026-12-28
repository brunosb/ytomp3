# YToMP3

Aplicativo Windows e Android para baixar o áudio de vídeos próprios ou autorizados do YouTube e converter para MP3, com processamento local e interface compartilhada.

## Recursos

- Escolha da pasta de destino.
- Download e conversão local usando `yt-dlp` + FFmpeg.
- Atualização automática do `yt-dlp` antes das operações no Windows e no Android.
- Android: pasta pelo seletor do sistema, conversão local e serviço com notificação.
- APK Android ARM64 de teste e instalador Windows publicados juntos nas Releases.
- Builds e testes nativos pela CI, sem instalar SDKs no servidor de desenvolvimento.

## Desenvolvimento

```bash
npm install
npm test
npm run build:ui
npm run tauri:dev
```

## Downloads

O `.exe` Windows e o `.apk` Android ficam na **mesma Release**:

- [Releases e versão mais recente](https://github.com/brunosb/ytomp3/releases/latest)
- [Download direto do APK Android ARM64](https://github.com/brunosb/ytomp3/releases/latest/download/YToMP3-Android-arm64-debug.apk)

Esses links de Release não dependem da retenção de sete dias dos artefatos do Actions. O APK continua sendo de teste/debug; uma assinatura diferente da versão anterior pode exigir desinstalação antes de instalar.

O workflow `Build installer and Android release` executa os testes e builds das duas plataformas antes de publicar. Publica em pushes para `main` ou em execução manual com `publish=true`; a opção manual vem desativada por padrão. A tag usa a versão sincronizada de `package.json`, `src-tauri/tauri.conf.json` e Cargo. Branches de validação não publicam por conta própria. `build-info.json` registra a revisão exata e os hashes dos dois instaladores; `SHA256SUMS.txt` permite conferir os downloads.

Para arquitetura, build, instalação do APK de teste e validação em aparelho, consulte [Android](docs/ANDROID.md). O APK debug não substitui uma release assinada de produção.
