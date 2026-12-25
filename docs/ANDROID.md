# Android no mesmo repositório

## Arquitetura

- `src/`: interface React compartilhada, com layout responsivo.
- `src/download-client.ts`: contrato de plataforma, validação da URL e estado do download.
- `src/platform.ts`: roteamento para comandos desktop ou plugin Android.
- `src-tauri/src/commands.rs` e `updater.rs`: implementação Windows preservada.
- `src-tauri/plugins/tauri-plugin-mobile-download/`: ponte Rust/Kotlin, motor Android local, serviço em primeiro plano e exportação pelo Storage Access Framework.
- `src-tauri/tauri.windows.conf.json`: executáveis Windows e instalador NSIS.
- `src-tauri/tauri.android.conf.json`: configuração Android sem executáveis Windows.

O escopo é o mesmo do desktop: um link de vídeo por operação, extração do áudio em MP3, seleção do destino e processamento no próprio dispositivo. Não há servidor de conversão, login, DRM, fila de playlists ou download do vídeo completo.

## APK de teste

O workflow **Android APK and desktop regression** gera um APK **debug ARM64** para Android 8/API 26 ou superior. O artefato se chama `YToMP3-Android-ARM64-debug`, com retenção de sete dias. Ele não publica release nem altera a Play Store.

Baixe e extraia o artefato do GitHub Actions e instale o `.apk` no aparelho. O Android pode solicitar autorização para instalar aplicativos dessa origem. Este APK serve para validação, não é uma distribuição de produção com identidade de assinatura permanente. APKs debug de runners diferentes podem ter assinaturas diferentes: uma atualização poderá exigir desinstalar a versão de teste anterior.

Ao abrir:

1. Escolha uma pasta no seletor do Android; o acesso é persistido sem solicitar acesso amplo ao armazenamento.
2. Cole uma URL de um vídeo próprio ou autorizado.
3. Toque em **BAIXAR MP3**.
4. Aguarde a conclusão e confira o arquivo na pasta escolhida.

O estado do serviço pode ser consultado ao reabrir a interface. Uma interrupção pelo sistema não equivale a retomada automática do download. Não há garantia de funcionamento para vídeos privados, protegidos ou indisponíveis, nem de compatibilidade permanente com mudanças do YouTube.

## Desenvolvimento

Pré-requisitos: Node.js 22 atualizado, Rust, JDK e Android SDK/NDK configurados de acordo com a documentação do Tauri. O projeto Android hospedeiro é gerado pelo CLI travado no `package-lock.json`; não mantenha uma cópia manual divergente no Git.

```bash
npm ci
npm test
python3 -m unittest discover -s tests -p 'test_*.py'
npm run build:ui
npm run android:init
npm run android:dev
# APK de teste ARM64, sem precisar de emulador:
npm run android:build
```

Para poupar disco no servidor de desenvolvimento, use o build do GitHub Actions. Não é necessário instalar SDK, NDK, JDK, Rust nem emulador localmente para executar os testes de contrato e gerar a interface web.

Após um build Android, os testes Kotlin podem ser executados no hospedeiro gerado:

```bash
cd src-tauri/gen/android
./gradlew :tauri-plugin-mobile-download:testDebugUnitTest --no-daemon --max-workers=2
```

## Validação e limites

Os testes de contrato cobrem roteamento, validação de URL, destino, cancelamento do seletor e distinção entre início e conclusão do serviço. Os testes de configuração verificam isolamento dos recursos Windows. O teste de renderização verifica a estrutura acessível da interface; não é um teste de dispositivo.

`scripts/verify-apk.py` confere integridade do ZIP, presença das bibliotecas ARM64 e ausência de executáveis Windows. A CI também verifica a assinatura com `apksigner`. Isso comprova empacotamento, não a execução no aparelho.

Antes de considerar a versão pronta para distribuição, validar em aparelho real: MP3 reproduzível de conteúdo próprio/autorizado, pasta persistente após reabertura, tela bloqueada, rede interrompida, falta de espaço, revogação do acesso à pasta e encerramento do processo pelo sistema. A compatibilidade do extrator com o YouTube exige manutenção independente da interface.

### Limite conhecido: aparelhos com páginas de 16 KB

A verificação do APK exige alinhamento de 16 KB nos executáveis ARM64 principais, incluindo a biblioteca Rust. Entretanto, a inspeção dos arquivos internos do FFmpeg 0.18.1 encontrou cinco bibliotecas WebP ainda alinhadas a 4 KB (`libsharpyuv`, `libwebpdecoder`, `libwebp`, `libwebpdemux`, `libwebpmux`). A compatibilidade completa com aparelhos de 16 KB permanece pendente e não é garantida por este APK de teste. Corrigir essas bibliotecas de terceiros e validar no aparelho é uma etapa adicional; o alinhamento da biblioteca Rust, sozinho, não resolve essa dependência.

O workflow Windows original continua separado e sem mudança no comportamento de publicação da `main`. A nova CI compila também o instalador em branches/PRs para detectar regressões, sem publicar releases desse build.
