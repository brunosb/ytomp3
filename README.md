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

## Downloads e escopo

Abra as [Releases](https://github.com/brunosb/ytomp3/releases) e confira as plataformas nas notas e em `build-info.json`. Uma Release pode atualizar **Android**, **Windows** ou **ambos**; uma plataforma adiada continua na sua Release anterior, sem copiar, renomear ou atribuir uma nova versão ao binário antigo. O link `/releases/latest` não garante conter APK e EXE: baixe o asset da Release que inclui a plataforma desejada. Os assets da Release são arquivos diretos, sem ZIP nem expiração pela retenção de sete dias do Actions.

Quando incluído, `YToMP3-Android-arm64.apk` é **release**, não depurável, assinado com identidade permanente PKCS12 e certificado conferido pela CI. Para migrar de debug, desinstale a versão anterior uma vez (isso remove os dados locais); atualizações release mantêm a assinatura e aumentam o `versionCode`. O usuário confirmou o funcionamento do APK anterior no aparelho; isso não substitui a matriz completa de cenários nem valida automaticamente o APK de uma revisão futura. A compatibilidade completa com páginas de 16 KB continua não garantida pelas bibliotecas WebP do FFmpeg.

## Seleção de CI e publicação

O workflow **Build installer and Android release** (`build.yml`) tem `targets=auto` como padrão, além de `targets=both`, `targets=android` e `targets=windows` para escolha **manual**. `publish=false` é o padrão manual e apenas valida; `publish=true` permite publicar somente após todos os gates selecionados. O workflow `android.yml` isolado apenas valida/gera artefatos. PRs nunca assinam nem publicam.

- **Auto em push:** compara os SHAs exatos `before` e `after` do evento, incluindo pushes com múltiplos commits e merges; não usa o último commit como aproximação.
- **Auto em PR:** compara `base.sha` e `head.sha` e valida o código no SHA de origem do PR, sem secrets de assinatura.
- **Auto manual:** compara com a origem da maior tag estável canônica `vX.Y.Z` disponível no histórico completo; tags mutáveis como `latest` não são base. Sem base confiável/ancestral, usa ambos.
- UI/`src`, dependências/configuração comuns, pipeline de release, caminhos desconhecidos, exclusões/renomes e falha de histórico selecionam **ambos**. Plugin e scripts Android selecionam **Android**; comandos Rust desktop, updater, preparação/configuração Windows selecionam **Windows**. Documentação apenas mantém a verificação pura e não publica.
- Exceção **version-only**: o seletor lê os blobs Git dos manifestos e ignora somente a versão global do aplicativo (`package.json`, versão de topo e `packages[''].version` do lock npm, `package.version` do Cargo, versão somente do pacote raiz `ytomp3` no Cargo.lock e `version` do Tauri). Mudanças reais de dependência/configuração ou erro de parsing continuam selecionando ambos. Código Windows + bump global continua Windows; código Android + bump global continua Android. Bump de versão sem mudança funcional seleciona ambos, nunca documentação apenas.

Os testes compartilhados sempre executam, inclusive sem plataforma nativa selecionada. Android selecionado conserva assinatura, pin, recibo, hash, testes Kotlin e inspeção dos 13 construtores ZIP pós-R8. Windows selecionado conserva os testes Rust, build real e lock travado. Windows-only não exige chave, APK nem recibo Android. O publicador exige sucesso **de todos os jobs nativos selecionados**; `skipped` não vale como sucesso de uma plataforma selecionada.

Cada binário vem do **mesmo run e SHA**: não há reaproveitamento de assets de Releases anteriores. O EXE traz comprovante de build com versão, SHA, run e hash; o APK mantém seu comprovante de verificação. Android-only e Windows-only geram **três assets** (binário selecionado, `build-info.json`, `SHA256SUMS.txt`); `both` gera **quatro**. Manifesto e notas declaram plataformas selecionadas/adiadas e apontam às Releases anteriores. O mutex global de publicação e o guard de tag/assets impedem trocar código sob uma versão existente ou reter um binário fora do escopo. A tag é sempre `v` + versão canônica do aplicativo; se já aponta para outro código, aumente a versão — nunca mova a tag nem renomeie binários antigos.

**Entrega conjunta planejada 0.1.5:** escolher explicitamente **`targets=both`**, validar Windows e Android da revisão final e só então autorizar a publicação. A correção/prova nativa Windows e o bump de versão são trabalhos separados desta seleção de CI. A integração na `main` continua **sem autorização atual**: estas alterações ficam preparadas na feature branch, não fazem merge automático e só ativarão a seleção em pushes da `main` após revisão e autorização explícita de merge.

Para arquitetura, assinatura, build e instalação, consulte [Android](docs/ANDROID.md). Não há publicação na Play Store.
