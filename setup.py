"""
Build hook: write the git commit into src/open3e/_scm_version.py, shown by `open3e --help`.

The version itself is set by hand in pyproject.toml. setuptools_scm stays a build
requirement, as it adds all files tracked by git (e.g. Open3Edatapoints.json) to the
package, but it no longer writes this file since the version is not dynamic.
Without git (e.g. a build from a zip archive) an existing file is kept.
"""

import os
import subprocess

from setuptools import setup
from setuptools.command.build_py import build_py

HERE = os.path.dirname(os.path.abspath(__file__))
VERSION_FILE = os.path.join(HERE, "src", "open3e", "_scm_version.py")


def git_ref():
    try:
        ref = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=HERE,
                             capture_output=True, text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=HERE,
                               capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    return ref + ("-dirty" if dirty else "") if ref else None


class BuildPyWithGitRef(build_py):
    def run(self):
        ref = git_ref()
        if ref is not None:
            with open(VERSION_FILE, "w") as f:
                f.write(f'git_ref = "{ref}"\n')
        super().run()


setup(cmdclass={"build_py": BuildPyWithGitRef})
