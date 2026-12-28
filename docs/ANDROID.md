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

## APK release assinado

O workflow **Android APK and desktop regression** gera um APK **release ARM64**, não depurável e assinado com identidade permanente PKCS12, para Android 8/API 26 ou superior. O artefato se chama `YToMP3-Android-ARM64-release`, com retenção de sete dias. O workflow reutilizável também é chamado por **Build installer and Android release**. Por padrão (`targets=both`), aguarda os testes e as duas compilações e publica o APK junto do instalador Windows na mesma Release/tag, da mesma revisão. A publicação acontece na `main` ou mediante execução manual com `publish=true` (padrão `false`); uma validação comum de feature branch não publica. Nenhum desses fluxos publica na Play Store.

### Entrega APK-first autorizada

Somente uma execução **manual** com `targets=android` pula o job `windows-regression`. O input é uma escolha explícita (`both`/`android`, padrão `both`), repassado como string ao workflow reutilizável. Pushes e PRs conservam os gates Windows; pushes para `main` sempre usam `both`. O modo Android mantém todos os testes compartilhados, os testes Kotlin, o build release assinado e a verificação de assinatura/identidade/ABI/bibliotecas nativas; não é um build debug nem um bypass de validação Android.

Após revisão independente, no workflow **build.yml** e na branch `fix/engine-updates-and-releases`:

- Validação remota sem publicação: `targets=android`, `publish=false`.
- Entrega APK-only autorizada: `targets=android`, `publish=true`.
- Fluxo padrão futuro: `targets=both`, com `publish=true` somente quando a publicação for desejada; falha de qualquer plataforma bloqueia a Release.

A entrega v0.1.3 APK-only terá exatamente `YToMP3-Android-arm64.apk`, `build-info.json` e `SHA256SUMS.txt` como assets. Manifesto e notas identificam o escopo Android e o Windows adiado/não testado nessa revisão. O EXE anterior permanece na [Release v0.1.2](https://github.com/brunosb/ytomp3/releases/tag/v0.1.2), sem alteração, cópia ou mudança de versão. Selecionar Android em **android.yml** diretamente apenas valida/gera artefatos; a publicação pertence a **build.yml**.

No celular, use o [download direto do APK da última Release](https://github.com/brunosb/ytomp3/releases/latest/download/YToMP3-Android-arm64.apk): não é ZIP nem exige navegar nos artefatos do Actions. Os artefatos temporários continuam disponíveis como alternativa de validação.

Instale o `.apk` baixado diretamente da Release; se optar pelo artefato do GitHub Actions, extraia o ZIP antes. O Android pode solicitar autorização para instalar aplicativos dessa origem. O arquivo publicado tem assinatura permanente conferida contra `src-tauri/android-signing-certificate.json`. A migração de um APK debug anterior (inclusive 0.1.2/0.1.3) exige desinstalá-lo uma vez por diferença de assinatura; isso remove os dados locais e exige escolher a pasta novamente. Releases posteriores mantêm a chave e precisam de versão maior: a CI verifica `versionName` e o `versionCode` derivado pelo Tauri (`major * 1000000 + minor * 1000 + patch`; 0.1.3 corresponde a 1003). Não reutilize a mesma versão para uma atualização. Ser release assinado não comprova execução no aparelho nem prontidão para produção.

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
# Debug ARM64 local, sem assinatura release e nunca publicado:
npm run android:build:debug
# Release ARM64: requer as quatro variáveis Gradle de assinatura descritas abaixo:
npm run android:build
```

Para poupar disco no servidor de desenvolvimento, use o build do GitHub Actions. Não é necessário instalar SDK, NDK, JDK, Rust nem emulador localmente para executar os testes de contrato e gerar a interface web.

Após um build Android, os testes Kotlin podem ser executados no hospedeiro gerado:

```bash
cd src-tauri/gen/android
./gradlew :tauri-plugin-mobile-download:testDebugUnitTest --no-daemon --max-workers=2
```

## Assinatura e CI

O repositório usa exatamente quatro secrets, obrigatórios no workflow reutilizável e repassados explicitamente pelo chamador:

- `ANDROID_KEYSTORE_BASE64`: conteúdo base64, em uma linha, do keystore **PKCS12** persistente (`.p12`), não uma chave debug gerada por runner.
- `ANDROID_KEYSTORE_PASSWORD`: senha do keystore.
- `ANDROID_KEY_ALIAS`: alias da chave (`ytomp3`).
- `ANDROID_KEY_PASSWORD`: senha da chave.

Não registre valores no Git, logs, propriedades Gradle ou `GITHUB_ENV`. O backup permanente da chave e das senhas fica fora do repositório, sob controle do responsável; perdê-lo quebra a identidade das atualizações. O JSON de certificado no Git contém somente fingerprint SHA-256 público, alias e tipo de keystore; atualizá-lo é uma mudança de identidade a revisar, não um mecanismo de fallback.

Somente o passo de build no job Android confiável recebe os secrets; PRs, inclusive forks, não executam esse job e não recebem a chave. Os testes de contrato e a regressão Windows continuam nos PRs. Em pushes/execuções manuais autorizados, `scripts/build-android-release.py` exige os quatro secrets, decodifica o arquivo em uma subpasta privada de `RUNNER_TEMP` (pasta 0700, arquivo 0600), passa ao processo de build `ANDROID_KEYSTORE_PATH`, `ANDROID_KEYSTORE_PASSWORD`, `ANDROID_KEY_ALIAS` e `ANDROID_KEY_PASSWORD` e remove o arquivo em `finally`. Um passo `always()` remove resíduos em caso de interrupção. Nada disso é exportado para os passos seguintes.

Para release local, forneça essas quatro variáveis Gradle com `ANDROID_KEYSTORE_PATH` apontando ao `.p12`; o comando `npm run android:build` usa a variante release por padrão. Sem assinatura completa o Gradle recusa tarefas release; não há fallback para chave debug ou publicação de APK não assinado. `npm run android:build:debug` continua disponível sem essa chave para desenvolvimento local.

Antes do upload, `scripts/verify-android-release.py` exige um único APK release, executa `apksigner verify --verbose --print-certs`, compara o certificado ao fingerprint público e verifica via `aapt dump badging` que o aplicativo não é depurável/test-only, tem identidade/versão esperadas, API mínima 26 e ABI ARM64. Também executa a inspeção nativa de `verify-apk.py`. Só então copia os bytes para `verified-android/YToMP3-Android-arm64.apk` e grava `android-verification.json` com SHA-256, identidade, variante e revisão fonte.

O empacotador da Release exige esse comprovante, o mesmo SHA de origem, fingerprint e hash dos bytes recebidos nos dois modos; não renomeia um APK debug para fingir release. `build-info.json` registra plataformas, variante release, assinatura verificada e hashes dos arquivos selecionados; `SHA256SUMS.txt` confere os downloads. Em `both`, exige também o EXE da versão corrente, gerando quatro assets. Em `android`, não aceita diretório Windows, não inclui nem afirma ter testado EXE e gera três assets. A publicação aguarda o sucesso do workflow nativo para os alvos selecionados. A verificação da tag e o mutex global de publicação continuam obrigatórios em ambos os modos. O APK direto da Release não é ZIP e não expira com os artefatos temporários do Actions.

## Validação e limites

Os testes de contrato cobrem roteamento, validação de URL, destino, cancelamento do seletor e distinção entre início e conclusão do serviço. Os testes de configuração verificam isolamento dos recursos Windows. O teste de renderização verifica a estrutura acessível da interface; não é um teste de dispositivo.

`scripts/verify-apk.py` confere integridade do ZIP, presença das bibliotecas ARM64 e ausência de executáveis Windows. A CI bloqueia o upload sem assinatura correspondente ao certificado permanente e sem manifesto release não depurável. Os testes Kotlin `testDebugUnitTest` continuam sendo executados independentemente da variante do APK publicado. Isso comprova os gates de empacotamento, não a execução no aparelho.

Antes de considerar a versão pronta para distribuição, validar em aparelho real: MP3 reproduzível de conteúdo próprio/autorizado, pasta persistente após reabertura, tela bloqueada, rede interrompida, falta de espaço, revogação do acesso à pasta e encerramento do processo pelo sistema. A compatibilidade do extrator com o YouTube exige manutenção independente da interface.

### Limite conhecido: aparelhos com páginas de 16 KB

A verificação do APK exige alinhamento de 16 KB nos executáveis ARM64 principais, incluindo a biblioteca Rust. Entretanto, a inspeção dos arquivos internos do FFmpeg 0.18.1 encontrou cinco bibliotecas WebP ainda alinhadas a 4 KB (`libsharpyuv`, `libwebpdecoder`, `libwebp`, `libwebpdemux`, `libwebpmux`). A compatibilidade completa com aparelhos de 16 KB permanece pendente e não é garantida por este APK release. Corrigir essas bibliotecas de terceiros e validar no aparelho é uma etapa adicional; o alinhamento da biblioteca Rust, sozinho, não resolve essa dependência.

O pipeline de Release reutiliza a verificação e as compilações selecionadas (Android/Windows por padrão), evitando builds independentes que publiquem arquivos de revisões diferentes. A `main` só muda mediante integração explícita; uma Release manual pode apontar para a revisão testada de uma feature branch sem fazer merge na `main`. APK-first não declara Windows validado e não retoma a correção do build Windows adiado.

## Atualização do motor

As duas plataformas verificam a versão estável oficial do `yt-dlp` antes de iniciar as operações. O Android não usa um `.exe` Windows: atualiza o motor Python no armazenamento privado do aplicativo e mantém o runtime nativo do APK. O Windows usa o executável atualizado validado em vez de dar prioridade incondicional ao executável antigo empacotado.

A atualização precisa de rede e do serviço upstream disponível. Falhas de consulta/download não significam que uma nova versão foi instalada; a versão de trabalho é preservada e a falha deve ser informada. Também não há garantia de que atualizar o extrator resolva todo HTTP 403: restrições do vídeo, do serviço ou da conexão podem continuar existindo. A validação final de extração/conversão deve usar conteúdo próprio/autorizado no aparelho.
