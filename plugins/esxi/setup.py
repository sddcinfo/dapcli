from setuptools import find_packages, setup

setup(
    name="esxi-plugin",
    version="0.1.0",
    description="DAP/Cloudify plugin for VM lifecycle on standalone ESXi.",
    author="dap-cli contributors",
    license="MIT",
    python_requires=">=3.11,<3.12",
    package_dir={"": "src"},
    packages=find_packages(where="src"),
    package_data={"esxi_plugin": ["bin/govc"]},
    include_package_data=True,
    install_requires=["cloudify-common>=7.0.0"],
    extras_require={
        "test": ["pytest==9.0.3"],
        "dev": ["pytest==9.0.3", "ruff==0.15.13", "wagon[dist]==1.0.3"],
    },
    zip_safe=False,
)
