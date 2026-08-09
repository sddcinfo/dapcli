from setuptools import find_packages, setup

setup(
    name="powerscale-plugin",
    version="0.1.0",
    description="DAP/Cloudify plugin for Dell PowerScale (OneFS) lifecycle management.",
    author="dap-cli contributors",
    license="MIT",
    python_requires=">=3.11,<3.12",
    package_dir={"": "src"},
    packages=find_packages(where="src"),
    include_package_data=True,
    install_requires=[
        "cloudify-common>=7.0.0",
        "httpx==0.28.1",
    ],
    extras_require={
        "test": ["pytest==9.0.3"],
        "dev": ["pytest==9.0.3", "ruff==0.15.13", "wagon[dist]==1.0.3"],
    },
    zip_safe=False,
)
