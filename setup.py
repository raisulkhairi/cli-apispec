#!/usr/bin/env python3
"""setup.py for cli-anything-apidog. Install with: pip install -e ."""
from setuptools import setup, find_namespace_packages

with open("cli_anything/apidog/README.md", encoding="utf-8") as fh:
    long_description = fh.read()

setup(
    name="cli-anything-apidog",
    version="1.3.1",
    description="Offline CLI harness for Apidog-style API design on local OpenAPI files",
    long_description=long_description,
    long_description_content_type="text/markdown",
    packages=find_namespace_packages(include=["cli_anything.*"]),
    python_requires=">=3.10",
    install_requires=["click>=8.0.0", "prompt-toolkit>=3.0.0", "PyYAML>=6.0"],
    extras_require={"dev": ["pytest>=7.0.0"]},
    entry_points={"console_scripts": [
        "cli-anything-apidog=cli_anything.apidog.apidog_cli:main",
        "cli-apispec=cli_anything.apidog.browse_ui:main",
    ]},
    package_data={"cli_anything.apidog": ["skills/*.md"]},
    include_package_data=True,
    license="MIT",
    zip_safe=False,
)
