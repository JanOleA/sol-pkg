import json

with open("lfs_installed.txt", "r") as infile:
    data: list[str] = infile.readlines()

data = sorted(data)

out_data: dict = {
    "summary": {
        "package_count": 0,
        "installed_packages": []
    },
    "packages": {}
}

version_exceptions = {
    "tzdata": [6,999],
    "expect": [6,999],
    "tcl": [3,-4]
}

skip_exceptions = [
    "-html"
]

skipped = []

for line in data:
    line = line.strip().split(" ")[-1]

    if line.endswith("patch"):
        skipped.append(line)
        continue

    if line.endswith(".tgz"):
        line = line[:-4]
    elif line.endswith(".tar.xz") or line.endswith("tar.gz"):
        line = line[:-7]
    elif line.endswith(".tar.bz2"):
        line = line[:-8]
    else:
        print(f"Unknown package type or not a package: {line}")
        continue

    unique = False
    skip = False
    for name, lengths in version_exceptions.items():
        if line.startswith(name):
            length, endtrim = lengths
            packagename = line[:length]
            vparse = line[length:endtrim]
            unique = True

    for skip_name in skip_exceptions:
        if skip_name in line:
            skip = True

    if skip:
        skipped.append(line)
        continue
    
    if not unique:
        vsplit = line.split("-")
        vparse = vsplit[-1]
        packagename = "-".join(vsplit[:-1])

    out_data["summary"]["package_count"] += 1
    out_data["summary"]["installed_packages"].append(f"{packagename+',':30s}{vparse}")
    out_data["packages"][packagename] = {
        "version": vparse,
        "author": "",
        "license": "",
        "dependencies": {
            "required": [],
            "recommended": [],
            "optional": []
        }
    }

    print(f"{packagename:30s} {vparse}")

print("\nSkipped:")
for line in skipped:
    print(line)

with open("lfs_packages.json", "w") as outfile:
    outfile.write(json.dumps(out_data, indent=4))