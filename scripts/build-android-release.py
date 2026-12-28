"""Build a signed release with a runner-private, short-lived PKCS12 file.

The four secret values are supplied only to this process by the trusted CI step.
No value is printed or persisted in Gradle properties, GITHUB_ENV, or the repository.
"""
import base64
import binascii
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

SIGNING_SECRETS = ('ANDROID_KEYSTORE_BASE64', 'ANDROID_KEYSTORE_PASSWORD',
                   'ANDROID_KEY_ALIAS', 'ANDROID_KEY_PASSWORD')


def build_release(environment: dict, command=None) -> None:
    for name in ('RUNNER_TEMP', *SIGNING_SECRETS):
        if not environment.get(name, '').strip():
            raise ValueError(f'{name} is required for a signed Android release')
    runner_temp = Path(environment['RUNNER_TEMP']).resolve(strict=True)
    try:
        keystore = base64.b64decode(environment['ANDROID_KEYSTORE_BASE64'], validate=True)
    except (binascii.Error, ValueError):
        raise ValueError('Invalid Android keystore base64') from None
    if not keystore:
        raise ValueError('Empty Android keystore base64')
    private_dir = Path(tempfile.mkdtemp(prefix='ytomp3-signing-', dir=runner_temp))
    try:
        private_dir.chmod(0o700)
        path = private_dir / 'release.p12'
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(keystore)
        child_env = dict(environment, ANDROID_KEYSTORE_PATH=str(path))
        child_env.pop('ANDROID_KEYSTORE_BASE64', None)
        subprocess.run(command or ['npm', 'run', 'android:build'], env=child_env, check=True)
    finally:
        shutil.rmtree(private_dir)


if __name__ == '__main__':
    build_release(dict(os.environ))
