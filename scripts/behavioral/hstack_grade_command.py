"""Run one product check inside the grading container and report its own exit code."""
import json
import subprocess
import sys


if __name__ == '__main__':
    try:
        result = subprocess.run(sys.argv[1:], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except OSError as error:
        print(error, file=sys.stderr)
        sys.exit(127)
    print(json.dumps({'exit_code': result.returncode, 'output': result.stdout.decode(errors='replace')}))
