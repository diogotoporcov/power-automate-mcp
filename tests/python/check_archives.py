"""Check distribution boundaries after a clean build."""

import base64
import csv
import hashlib
import io
import struct
import subprocess
import sys
import tarfile
import tomllib
import zipfile
from email.parser import BytesHeaderParser
from pathlib import Path
from tempfile import TemporaryDirectory

_LICENSES = ["LICENSE", "licenses/dotnet-license.txt", "licenses/dotnet-third-party-notices.txt"]


def _verify_record(binary: zipfile.ZipFile, record: str) -> None:
    rows = list(csv.reader(io.StringIO(binary.read(record).decode())))
    _verify(
        [row[0] for row in rows], {name for name in binary.namelist() if not name.endswith("/")}
    )

    for name, digest, size in rows:
        if name == record:
            if digest or size:
                raise ValueError("Unexpected RECORD self-digest")

            continue

        data = binary.read(name)
        encoded = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=")

        if digest != "sha256=" + encoded.decode() or size != str(len(data)):
            raise ValueError(f"Incorrect RECORD entry for {name}")


def _verify_native(binary: zipfile.ZipFile, member: str) -> None:
    data = binary.read(member)

    if not 1024**2 <= len(data) <= 64 * 1024**2:
        raise ValueError("Unexpected library size")

    if sys.platform == "win32":
        offset = struct.unpack_from("<I", data, 60)[0]

        if data[:2] != b"MZ" or data[offset : offset + 6] != b"PE\0\0\x64\x86":
            raise ValueError("Expected an x64 PE library")

    elif data[:6] != b"\x7fELF\x02\x01" or struct.unpack_from("<HH", data, 16) != (3, 62):
        raise ValueError("Expected an x86-64 ELF shared object")

    # Unloading Native AOT is unsupported. Probe in a disposable interpreter.
    with TemporaryDirectory() as directory:
        path = Path(directory).resolve() / Path(member).name
        path.write_bytes(data)
        subprocess.run(
            [
                sys.executable,
                "-I",
                "-c",
                """
import ctypes, sys
library = ctypes.CDLL(sys.argv[1])
library.pad_regex_run
abi = library.pad_regex_abi
abi.argtypes = []
abi.restype = ctypes.c_int32
if abi() != 1:
    raise ValueError("Unexpected ABI")
""",
                str(path),
            ],
            check=True,
        )


def _verify(names: list[str], expected: set[str]) -> None:
    actual = set(names)

    if len(actual) != len(names):
        raise ValueError("Duplicate archive entry")

    if actual != expected:
        raise ValueError(
            f"Unexpected files: {actual - expected}, missing files: {expected - actual}"
        )


def _verify_license(metadata: bytes, license_text: bytes) -> None:
    headers = BytesHeaderParser().parsebytes(metadata)
    description = metadata.decode("utf-8").replace("\r\n", "\n").partition("\n\n")[2]
    readme = Path("README.md").read_text(encoding="utf-8")

    if headers.get("Description-Content-Type") != "text/markdown":
        raise ValueError("Unexpected README content type")

    project = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))["project"]
    marker = "<!-- mcp-name: io.github.diogotoporcov/power-automate-mcp -->"

    if headers.get("Version") != project["version"] or description.splitlines().count(marker) != 1:
        raise ValueError("Unexpected package version or Registry ownership")

    if description.rstrip() != readme.rstrip():
        raise ValueError("Distribution description differs from README")

    if headers.get_all("License-Expression") != ["GPL-3.0-only"]:
        raise ValueError("Unexpected SPDX license expression")

    if headers.get("Requires-Python") != ">=3.12" or headers.get("Provides-Extra"):
        raise ValueError("Unexpected Python requirements")

    if not any(dep.startswith("packaging>=") for dep in headers.get_all("Requires-Dist", [])):
        raise ValueError("Missing requirement parser dependency")

    if not any(dep.startswith("tomli-w") for dep in headers.get_all("Requires-Dist", [])):
        raise ValueError("Missing TOML writer dependency")

    if any(
        dep.lower().startswith(("pythonnet", "clr-loader"))
        for dep in headers.get_all("Requires-Dist", [])
    ):
        raise ValueError("Unexpected managed bridge dependency")

    if sorted(headers.get_all("License-File", [])) != _LICENSES:
        raise ValueError("Unexpected license file declaration")

    if license_text != Path("LICENSE").read_bytes():
        raise ValueError("Packaged license differs from checkout")


def main() -> None:
    """Require exactly the reviewed runtime files and public source material."""
    dist = Path(sys.argv[1] if len(sys.argv) > 1 else "dist")
    (wheel,) = dist.glob("power_automate_mcp-*.whl")
    (source,) = dist.glob("power_automate_mcp-*.tar.gz")
    project = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))["project"]
    release = f"power_automate_mcp-{project['version']}"

    if source.name != f"{release}.tar.gz":
        raise ValueError("Unexpected source distribution version")

    runtime = {
        "power_automate_mcp/" + name
        for name in (
            "__init__.py",
            "__main__.py",
            "canvas.py",
            "catalog.py",
            "resources.py",
            "console.py",
            "automation/console.py",
            "automation/diagnostics.py",
            "automation/environments.py",
            "automation/library.py",
            "automation/commands.py",
            "data/locales/en-US/console.json",
            "models.py",
            "server.py",
            "doctor.py",
            "config_export.py",
            "installation.py",
            "path_setup.py",
            "modes.py",
            "policy.py",
            "regex_engine.py",
            "regex_tools.py",
            "environment.py",
            "sessions.py",
            "explore.py",
            "management.py",
            "automation/functions.py",
            "automation/trees.py",
            "robin.py",
            "authoring.py",
            "composition.py",
            "emission.py",
            "serialization.py",
            "editing.py",
            "automation/authoring.py",
            "automation/properties.py",
            "automation/selection.py",
            "automation/panels.py",
            "automation/clipboard.py",
            "automation/workspace.py",
            "subflows.py",
            "designer.py",
            "view.py",
            "execution.py",
            "deadlines.py",
            "debugging.py",
            "automation/execution.py",
            "automation/debugging.py",
            "automation/inspection.py",
            "lifecycle.py",
            "automation/lifecycle.py",
            "automation/__init__.py",
            "automation/canvas.py",
            "automation/reading.py",
            "automation/interaction.py",
            "automation/navigation.py",
            "automation/worker.py",
            "automation/runtime.py",
            "automation/windows.py",
            "automation/uia.py",
            "data/locales/en-US/designer.json",
            "data/locales/pt-BR/designer.json",
            "data/locales/pt-BR/console.json",
            "data/actions/clipboard/clear_clipboard_contents.json",
            "data/actions/clipboard/get_clipboard_text.json",
            "data/actions/clipboard/set_clipboard_text.json",
            "data/actions/compression/unzip_files.json",
            "data/actions/compression/zip_files.json",
            "data/actions/date_time/add_to_datetime.json",
            "data/actions/date_time/get_current_date_and_time.json",
            "data/actions/date_time/subtract_dates.json",
            "data/actions/file/convert_base64_to_file.json",
            "data/actions/file/convert_binary_data_to_file.json",
            "data/actions/file/convert_file_to_base64.json",
            "data/actions/file/convert_file_to_binary_data.json",
            "data/actions/file/copy_files.json",
            "data/actions/file/delete_files.json",
            "data/actions/file/get_file_path_part.json",
            "data/actions/file/get_temporary_file.json",
            "data/actions/file/if_file_exists.json",
            "data/actions/file/move_files.json",
            "data/actions/file/read_from_csv_file.json",
            "data/actions/file/read_text_from_file.json",
            "data/actions/file/rename_files.json",
            "data/actions/file/wait_for_file.json",
            "data/actions/file/write_text_to_file.json",
            "data/actions/file/write_to_csv_file.json",
            "data/actions/flow_control/if_safe_stop_requested.json",
            "data/actions/flow_control/throw_custom_error.json",
            "data/actions/folder/copy_folder.json",
            "data/actions/folder/create_folder.json",
            "data/actions/folder/delete_folder.json",
            "data/actions/folder/empty_folder.json",
            "data/actions/folder/get_files_in_folder.json",
            "data/actions/folder/get_special_folder.json",
            "data/actions/folder/get_subfolders_in_folder.json",
            "data/actions/folder/if_folder_exists.json",
            "data/actions/folder/move_folder.json",
            "data/actions/folder/rename_folder.json",
            "data/actions/http/download_from_web.json",
            "data/actions/http/invoke_web_service.json",
            "data/actions/message_boxes/display_custom_form.json",
            "data/actions/message_boxes/display_input_dialog.json",
            "data/actions/message_boxes/display_message.json",
            "data/actions/message_boxes/display_select_date_dialog.json",
            "data/actions/message_boxes/display_select_file_dialog.json",
            "data/actions/message_boxes/display_select_folder_dialog.json",
            "data/actions/message_boxes/display_select_from_list_dialog.json",
            "data/actions/system/delete_windows_environment_variable.json",
            "data/actions/system/get_windows_environment_variable.json",
            "data/actions/system/if_process.json",
            "data/actions/cryptography/decrypt_text_with_aes.json",
            "data/actions/cryptography/decrypt_to_file_with_aes.json",
            "data/actions/cryptography/encrypt_from_file_with_aes.json",
            "data/actions/cryptography/encrypt_text_with_aes.json",
            "data/actions/cryptography/hash_from_file.json",
            "data/actions/cryptography/hash_from_file_with_key.json",
            "data/actions/cryptography/hash_text.json",
            "data/actions/cryptography/hash_text_with_key.json",
            "data/actions/mouse_and_keyboard/block_input.json",
            "data/actions/mouse_and_keyboard/get_keyboard_identifier.json",
            "data/actions/mouse_and_keyboard/get_mouse_position.json",
            "data/actions/mouse_and_keyboard/move_mouse.json",
            "data/actions/mouse_and_keyboard/move_mouse_to_text_on_screen_ocr.json",
            "data/actions/mouse_and_keyboard/press_release_key.json",
            "data/actions/mouse_and_keyboard/send_keys.json",
            "data/actions/mouse_and_keyboard/send_mouse_click.json",
            "data/actions/mouse_and_keyboard/set_key_state.json",
            "data/actions/mouse_and_keyboard/set_keyboard_identifier.json",
            "data/actions/mouse_and_keyboard/wait_for_mouse.json",
            "data/actions/mouse_and_keyboard/wait_for_shortcut_key.json",
            "data/actions/pdf/extract_images_from_pdf.json",
            "data/actions/pdf/extract_pdf_file_pages_to_new_pdf_file.json",
            "data/actions/pdf/extract_tables_from_pdf.json",
            "data/actions/pdf/extract_text_from_pdf.json",
            "data/actions/pdf/merge_pdf_files.json",
            "data/actions/scripting/run_dos_command.json",
            "data/actions/scripting/run_javascript.json",
            "data/actions/scripting/run_powershell_script.json",
            "data/actions/scripting/run_net_script.json",
            "data/actions/scripting/run_python_script.json",
            "data/actions/scripting/run_vbscript.json",
            "data/locales/en-US/actions/cryptography.json",
            "data/locales/en-US/actions/mouse_and_keyboard.json",
            "data/locales/en-US/actions/pdf.json",
            "data/locales/en-US/actions/scripting.json",
            "data/actions/system/ping.json",
            "data/actions/system/run_application.json",
            "data/actions/system/set_windows_environment_variable.json",
            "data/actions/system/terminate_process.json",
            "data/actions/system/wait_for_process.json",
            "data/actions/text/append_line_to_text.json",
            "data/actions/text/change_text_case.json",
            "data/actions/text/convert_datetime_to_text.json",
            "data/actions/text/convert_number_to_text.json",
            "data/actions/text/convert_text_to_datetime.json",
            "data/actions/text/convert_text_to_number.json",
            "data/actions/text/create_html_content.json",
            "data/actions/text/create_random_text.json",
            "data/actions/text/crop_text.json",
            "data/actions/text/escape_text_for_regular_expression.json",
            "data/actions/text/get_subtext.json",
            "data/actions/text/join_text.json",
            "data/actions/text/pad_text.json",
            "data/actions/text/parse_text.json",
            "data/actions/text/recognize_entities_in_text.json",
            "data/actions/text/replace_text.json",
            "data/actions/text/reverse_text.json",
            "data/actions/text/split_text.json",
            "data/actions/text/trim_text.json",
            "data/actions/variables/data_table/clear_data_table.json",
            "data/actions/variables/data_table/convert_data_table_to_text.json",
            "data/actions/variables/data_table/create_new_data_table.json",
            "data/actions/variables/data_table/delete_column_from_data_table.json",
            "data/actions/variables/data_table/delete_duplicate_rows_from_data_table.json",
            "data/actions/variables/data_table/delete_empty_rows_from_data_table.json",
            "data/actions/variables/data_table/delete_row_from_data_table.json",
            "data/actions/variables/data_table/filter_data_table.json",
            "data/actions/variables/data_table/find_or_replace_in_data_table.json",
            "data/actions/variables/data_table/insert_column_into_data_table.json",
            "data/actions/variables/data_table/insert_row_into_data_table.json",
            "data/actions/variables/data_table/join_data_tables.json",
            "data/actions/variables/data_table/merge_data_tables.json",
            "data/actions/variables/data_table/read_from_csv_text_variable.json",
            "data/actions/variables/data_table/sort_data_table.json",
            "data/actions/variables/data_table/update_data_table_item.json",
            "data/actions/variables/retrieve_data_table_column_into_list.json",
            "data/actions/variables/add_item_to_list.json",
            "data/actions/variables/clear_list.json",
            "data/actions/variables/convert_custom_object_to_json.json",
            "data/actions/variables/convert_json_to_custom_object.json",
            "data/actions/variables/create_new_list.json",
            "data/actions/variables/decrease_variable.json",
            "data/actions/variables/filter_list.json",
            "data/actions/variables/find_common_list_items.json",
            "data/actions/variables/generate_random_number.json",
            "data/actions/variables/increase_variable.json",
            "data/actions/variables/merge_lists.json",
            "data/actions/variables/remove_duplicate_items_from_list.json",
            "data/actions/variables/remove_item_from_list.json",
            "data/actions/variables/reverse_list.json",
            "data/actions/variables/shuffle_list.json",
            "data/actions/variables/sort_list.json",
            "data/actions/variables/subtract_lists.json",
            "data/actions/variables/truncate_number.json",
            "data/actions/windows_services/if_service.json",
            "data/actions/windows_services/pause_service.json",
            "data/actions/windows_services/resume_service.json",
            "data/actions/windows_services/start_service.json",
            "data/actions/windows_services/stop_service.json",
            "data/actions/windows_services/wait_for_service.json",
            "data/actions/xml/execute_xpath_expression.json",
            "data/actions/xml/get_xml_element_attribute.json",
            "data/actions/xml/get_xml_element_value.json",
            "data/actions/xml/insert_xml_element.json",
            "data/actions/xml/read_xml_from_file.json",
            "data/actions/xml/remove_xml_element.json",
            "data/actions/xml/remove_xml_element_attribute.json",
            "data/actions/xml/set_xml_element_attribute.json",
            "data/actions/xml/set_xml_element_value.json",
            "data/actions/xml/write_xml_to_file.json",
            "data/locales/en-US/actions/clipboard.json",
            "data/locales/en-US/actions/compression.json",
            "data/locales/en-US/actions/date_time.json",
            "data/locales/en-US/actions/file.json",
            "data/locales/en-US/actions/flow_control.json",
            "data/locales/en-US/actions/folder.json",
            "data/locales/en-US/actions/http.json",
            "data/locales/en-US/actions/message_boxes.json",
            "data/locales/en-US/actions/system.json",
            "data/locales/en-US/actions/text.json",
            "data/locales/en-US/actions/variables.json",
            "data/locales/en-US/actions/windows_services.json",
            "data/locales/en-US/actions/xml.json",
        )
    }

    windows = sys.platform == "win32"
    member = "power_automate_mcp/" + ("PadRegex.dll" if windows else "PadRegex.so")
    platforms = ["win_amd64"] if windows else ["linux_x86_64", "manylinux_2_39_x86_64"]
    tag = wheel.stem.removeprefix(release + "-")

    if tag not in {"py3-none-" + platform for platform in platforms}:
        raise ValueError("Unexpected wheel tag")

    metadata = {
        f"{release}.dist-info/{name}"
        for name in ("WHEEL", "METADATA", "entry_points.txt", "RECORD", "licenses/LICENSE")
    }

    metadata.update(f"{release}.dist-info/licenses/{path}" for path in _LICENSES)

    documents = {
        "docs/decisions/0007-native-regex.md",
        "docs/decisions/0008-robin-authoring.md",
        "docs/decisions/0009-designer-catalog-paths.md",
        "docs/decisions/0010-localized-resources.md",
        "docs/decisions/0011-variant-emission.md",
        "docs/decisions/0012-operational-modes.md",
        "docs/decisions/0013-local-launcher-setup.md",
        "docs/serialization.md",
        "docs/dotnet-script.md",
        "docs/dotnet/assemblies.md",
        "docs/dotnet/binary-data.md",
        "docs/dotnet/custom-objects.md",
        "docs/dotnet/data-tables.md",
        "docs/dotnet/data-types.md",
        "docs/dotnet/files-and-folders.md",
        "docs/dotnet/troubleshooting.md",
        "docs/automation.md",
        "docs/configuration.md",
        "docs/debugging.md",
        "docs/installation.md",
        "docs/tools.md",
        "tools/reference.py",
        "examples/README.md",
        "examples/contact-cleaner/README.md",
        "examples/contact-cleaner/expected/contacts.txt",
        "examples/contact-cleaner/input/customer-contacts.txt",
        "examples/file-organizer/README.md",
        "examples/file-organizer/input/incoming.zip",
        "examples/file-organizer/input/incoming/8E4B7C-0038.pdf",
        "examples/file-organizer/input/incoming/8E4B7C-0039.PDF",
        "examples/file-organizer/input/incoming/README",
        "examples/file-organizer/input/incoming/application.log",
        "examples/file-organizer/input/incoming/customer-list.csv",
        "examples/file-organizer/input/incoming/inventory.xml",
        "examples/file-organizer/input/incoming/meeting-notes.txt",
        "examples/file-organizer/input/incoming/monthly-report.CSV",
        "examples/file-organizer/input/incoming/sales.report.final.csv",
        "examples/multi-format-file-processor/README.md",
        "examples/multi-format-file-processor/expected/summary.txt",
        "examples/multi-format-file-processor/input/incoming-batch.zip",
        "examples/paid-orders/README.md",
        "examples/paid-orders/expected/paid-orders.csv",
        "examples/paid-orders/input/orders-report.csv",
        "examples/text-normalizer/README.md",
        "examples/text-normalizer/expected/cleaned-names.txt",
        "examples/text-normalizer/input/customer-names.txt",
        "docs/catalog.md",
        "docs/compatibility.md",
        "docs/regex.md",
        "README.md",
        "CONTRIBUTING.md",
        "SECURITY.md",
        "CHANGELOG.md",
        "server.json",
        "docs/architecture.md",
        "docs/engineering.md",
        "docs/decisions/README.md",
        "docs/decisions/0001-single-python-distribution.md",
        "docs/decisions/0002-core-and-transport-separation.md",
        "docs/decisions/0003-data-driven-action-catalog.md",
        "docs/decisions/0004-strict-validation-at-external-boundaries.md",
        "docs/decisions/0005-native-designer-interaction.md",
        "docs/decisions/0006-persistent-windows-worker.md",
    }

    public = documents | {
        "LICENSE",
        "tests/python/test_builder.py",
        "tests/python/test_serialization.py",
        "tests/python/test_text.py",
        "tests/python/test_authoring.py",
        "tests/python/test_desktop_actions.py",
        "tests/python/test_data_table_actions.py",
        "tests/python/test_dotnet_script.py",
        "tests/python/test_output_variables.py",
        "tests/fixtures/text_programs.json",
        "tests/fixtures/authoring.json",
        "tests/fixtures/desktop_actions.json",
        "tests/fixtures/data_table_actions.json",
        "tests/fixtures/dotnet_script.json",
        "tests/fixtures/native_actions.json",
        "tests/python/test_console.py",
        "tests/fixtures/catalog/baseline.json",
        "tests/fixtures/catalog/partial.json",
        "tools/__init__.py",
        "tools/catalog/__init__.py",
        "tools/catalog/__main__.py",
        "tools/catalog/ingest.py",
        "tools/catalog/models.py",
        "tools/catalog/compiler.py",
        "tools/catalog/compare.py",
        ".editorconfig",
        ".prettierrc.json",
        "uv.lock",
        "pyproject.toml",
        ".gitignore",
        "global.json",
        "hatch_build.py",
        ".config/dotnet-tools.json",
        "tests/fixtures/regex.json",
        "Directory.Build.props",
        "src/dotnet/RegexEngine/RegexEngine.csproj",
        "src/dotnet/RegexEngine/packages.lock.json",
        "src/dotnet/RegexEngine/Contracts.cs",
        "src/dotnet/RegexEngine/NativeExports.cs",
        "src/dotnet/RegexEngine/RegexEngine.cs",
        "src/dotnet/RegexEngine/ReplacementProcessor.cs",
        "tests/dotnet/RegexEngine.Tests/RegexEngine.Tests.csproj",
        "tests/dotnet/RegexEngine.Tests/packages.lock.json",
        "tests/dotnet/RegexEngine.Tests/EngineTests.cs",
        *_LICENSES,
        "PKG-INFO",
        "tests/python/check_archives.py",
        "tests/python/check_install.py",
        "tests/python/check_offline.py",
        "tests/python/test_canvas.py",
        "tests/python/test_editing.py",
        "tests/python/test_explore.py",
        "tests/python/test_management.py",
        "tests/python/test_view.py",
        "tests/python/test_execution.py",
        "tests/python/test_deadlines.py",
        "tests/python/test_debugging.py",
        "tests/python/test_inspection.py",
        "tests/python/test_lifecycle.py",
        "tests/python/test_catalog.py",
        "tests/python/test_docs.py",
        "tests/python/test_stdio.py",
        "tests/python/test_setup.py",
        "tests/python/test_cli.py",
        "tests/python/test_regex.py",
        "tests/python/test_sessions.py",
        "tests/python/test_subflows.py",
        "tests/python/test_interaction.py",
        "tests/python/synthetic_designer.py",
    }

    with zipfile.ZipFile(wheel) as binary:
        _verify(
            [n for n in binary.namelist() if not n.endswith("/")], runtime | metadata | {member}
        )
        _verify_record(binary, f"{release}.dist-info/RECORD")
        _verify_native(binary, member)

        headers = BytesHeaderParser().parsebytes(binary.read(f"{release}.dist-info/WHEEL"))

        if headers.get_all("Tag") != [tag] or headers.get_all("Root-Is-Purelib") != ["false"]:
            raise ValueError("Invalid platform wheel metadata")

        for path in _LICENSES:
            if binary.read(f"{release}.dist-info/licenses/{path}") != Path(path).read_bytes():
                raise ValueError(f"Incorrect license file {path}")

        _verify_license(
            binary.read(f"{release}.dist-info/METADATA"),
            binary.read(f"{release}.dist-info/licenses/LICENSE"),
        )

        for path in runtime:
            if binary.read(path) != (Path("src") / path).read_bytes():
                raise ValueError(f"Wheel differs from source: {path}")

    sources = {"src/" + path for path in runtime}

    with tarfile.open(source) as archive:
        if any(not (entry.isfile() or entry.isdir()) for entry in archive):
            raise ValueError("Unexpected source archive member type")

        _verify(
            [m.name for m in archive if not m.isdir()],
            {f"{release}/{n}" for n in public | sources},
        )

        info = archive.extractfile(f"{release}/PKG-INFO")
        license_file = archive.extractfile(f"{release}/LICENSE")

        if info is None or license_file is None:
            raise ValueError("Missing source metadata or license")

        _verify_license(info.read(), license_file.read())

        for path in (public | sources) - {"PKG-INFO"}:
            source_member = archive.extractfile(f"{release}/{path}")

            if source_member is None or source_member.read() != Path(path).read_bytes():
                raise ValueError(f"Source archive differs from checkout: {path}")


if __name__ == "__main__":
    main()
