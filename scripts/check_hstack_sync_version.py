"""Update the open hstack sync PR's version check when its head or main changes."""
import base64
import json
import os
import re
import subprocess
import sys


class InvalidManifest(ValueError):
    def __init__(self, ref, reason):
        super().__init__(f'{ref}: {reason}')
        self.ref = ref


def api(path, *options):
    response = subprocess.check_output(['gh', 'api', path, *options], text=True)
    return json.loads(response)


def version(repo, ref):
    manifest = api(f'repos/{repo}/contents/plugins/hstack/.claude-plugin/plugin.json?ref={ref}')
    content = base64.b64decode(manifest['content'])
    try:
        value = json.loads(content)['version']
    except (ValueError, KeyError, TypeError) as error:
        raise InvalidManifest(ref, 'plugin.json must contain a version field in a JSON object') from error
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', value):
        raise InvalidManifest(ref, f'invalid hstack version {value!r}')
    return tuple(map(int, value.split('.')))


def check(repo, run_url, *, event='pull_request'):
    owner = repo.split('/')[0]
    pulls = api(f'repos/{repo}/pulls?state=open&base=main&head={owner}:hstack-sync/main')
    for pull in pulls:
        if pull['head']['repo']['full_name'] != repo:
            continue
        head = pull['head']['sha']
        endpoint = f'repos/{repo}/statuses/{head}'

        def publish(state, description):
            api(endpoint, '-f', f'state={state}', '-f', 'context=validate / hstack sync version',
                '-f', f'description={description}', '-f', f'target_url={run_url}')

        publish('pending', 'Checking the open sync release against main')
        try:
            current = version(repo, 'main')
            proposed = version(repo, head)
        except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError) as error:
            publish('error', 'Could not read the hstack version on the PR or main. See the workflow log.')
            if event == 'push' and isinstance(error, InvalidManifest) and error.ref == head:
                print(error, file=sys.stderr)
                continue
            raise
        valid = proposed > current
        status = 'exceeds' if valid else 'must exceed'
        message = f'PR {".".join(map(str, proposed))} {status} main {".".join(map(str, current))}'
        publish('success' if valid else 'failure', message)
        if not valid and event == 'pull_request':
            raise SystemExit(message)


if __name__ == '__main__':
    repository = os.environ['GITHUB_REPOSITORY']
    check(repository, f"{os.environ['GITHUB_SERVER_URL']}/{repository}/actions/runs/{os.environ['GITHUB_RUN_ID']}",
          event=os.environ['GITHUB_EVENT_NAME'])
