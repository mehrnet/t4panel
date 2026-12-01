"""Import disposable router fixtures through a local bare Git origin."""
import shutil
import subprocess


def import_worktree(root, origin):
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "add", "--all"], check=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=CI", "-c",
                    "user.email=ci@example.invalid", "commit", "-qm", "fixture"], check=True)
    subprocess.run(["git", "clone", "-q", "--bare", "--no-hardlinks", str(root), str(origin)],
                   check=True)
    shutil.rmtree(root)
    subprocess.run(["git", "clone", "-q", "--no-hardlinks", str(origin), str(root)], check=True)
