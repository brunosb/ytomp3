# YToMP3

Aplicativo Windows e Android para baixar o áudio de vídeos próprios ou autorizados do YouTube e converter para MP3, com processamento local e interface compartilhada.

## Recursos

- Escolha da pasta de destino.
- Download e conversão local usando `yt-dlp` + FFmpeg.
- Atualização automática do `yt-dlp` antes das operações no Windows e no Android.
- Android: pasta pelo seletor do sistema, conversão local e serviço com notificação.
- APK Android ARM64 **release assinado** e instalador Windows nas Releases, com escopo de plataformas explícito.
- Builds e testes nativos pela CI, sem instalar SDKs no servidor de desenvolvimento.

## Desenvolvimento

```bash
npm install
npm test
npm run build:ui
npm run tauri:dev
```

## Downloads

Por padrão, o `.exe` Windows e o `.apk` Android são publicados na **mesma Release**, após os gates das duas plataformas. A entrega APK-first autorizada de **v0.1.3** tem escopo **somente Android**: não inclui EXE, não valida Windows dessa revisão e mantém o instalador anterior na [Release v0.1.2](https://github.com/brunosb/ytomp3/releases/tag/v0.1.2), sem copiá-lo ou renomeá-lo para v0.1.3.

- [Releases e versão mais recente](https://github.com/brunosb/ytomp3/releases/latest)
- [Download direto do APK Android ARM64](https://github.com/brunosb/ytomp3/releases/latest/download/YToMP3-Android-arm64.apk)

Esses links baixam o arquivo direto da Release, sem ZIP nem expiração pela retenção de sete dias do Actions. O APK é da variante **release**, não depurável, assinado com identidade permanente PKCS12 e certificado conferido pela CI. Para migrar de um APK debug antigo, desinstale-o uma vez (isso remove os dados locais); atualizações release posteriores usam a mesma assinatura e devem aumentar o `versionCode`.

O workflow `Build installer and Android release` usa `targets=both` por padrão: pushes para `main` e execuções manuais sem alteração dessa opção continuam exigindo testes e builds nativos Android/Windows da mesma revisão. Somente uma execução **manual** com `targets=android` pula o job Windows; todos os testes compartilhados, testes Kotlin, build release assinado e verificação nativa do APK permanecem obrigatórios. Publica em pushes para `main` ou em execução manual com `publish=true`; `publish=false` é o padrão e apenas valida. Branches de validação não publicam por conta própria; a `main` não recebe merge automático.

Para a entrega APK-first, selecione a revisão da branch `fix/engine-updates-and-releases` no workflow **build.yml**, com **`targets=android` e `publish=true`** após a revisão independente. Para validar sem publicar, mantenha **`publish=false`**. A tag usa a versão sincronizada de `package.json`, `src-tauri/tauri.conf.json` e Cargo. `build-info.json` registra revisão exata, plataformas, assinatura Android e hashes; no modo Android registra Windows como adiado/não testado. `SHA256SUMS.txt` permite conferir os downloads. Android-only gera exatamente três assets (APK, `build-info.json`, `SHA256SUMS.txt`); `both` gera esses três mais o EXE recém-compilado. O mutex global de publicação e a proteção contra tags de outra revisão valem nos dois modos.

Para arquitetura, assinatura, build e instalação, consulte [Android](docs/ANDROID.md). Variante release e assinatura verificada não substituem os testes em aparelho físico, ainda pendentes, nem garantem compatibilidade completa com páginas de 16 KB. Não há publicação na Play Store.
