# Virtual Environment (Conda)
1. Create a Conda environment with specified Python version (Requires Python 3.9+, but 3.11 was used during development)
```bash
conda create -n <env_name> Python=3.11
```
2. Activate the Conda environment:

```bash
conda activate 6612_final
```

# Static Analysis Tool Usage
When running commands, run them from the root directory of the static analysis tools folder.
```bash
python scan.py scan <extension_dir> <extension_name> <output_dir>
```
```bash
python check_permissions.py <extension_dir> <extension_name>
```


