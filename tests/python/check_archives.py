"""Check distribution boundaries after a clean build."""

import argparse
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
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory

_LICENSES = ["LICENSE", "licenses/dotnet-license.txt", "licenses/dotnet-third-party-notices.txt"]


# Keep these reviewed paths independent of build selection.
_RUNTIME = {
    "data/actions/excel/add_new_worksheet.json",
    "data/actions/excel/advanced/activate_cell_in_excel_worksheet.json",
    "data/actions/excel/advanced/append_cells_in_excel_worksheet.json",
    "data/actions/excel/advanced/auto_fill_cells_in_excel_worksheet.json",
    "data/actions/excel/advanced/copy_cells_from_excel_worksheet.json",
    "data/actions/excel/advanced/copy_excel_worksheet.json",
    "data/actions/excel/advanced/delete_column_from_excel_worksheet.json",
    "data/actions/excel/advanced/delete_excel_worksheet.json",
    "data/actions/excel/advanced/delete_from_excel_worksheet.json",
    "data/actions/excel/advanced/delete_row_from_excel_worksheet.json",
    "data/actions/excel/advanced/find_and_replace_cells_in_excel_worksheet.json",
    "data/actions/excel/advanced/get_active_excel_worksheet.json",
    "data/actions/excel/advanced/get_all_excel_worksheets.json",
    "data/actions/excel/advanced/get_first_free_row_on_column_from_excel_worksheet.json",
    "data/actions/excel/advanced/get_selected_cell_range_from_excel_worksheet.json",
    "data/actions/excel/advanced/get_table_range_from_excel_worksheet.json",
    "data/actions/excel/advanced/insert_column_to_excel_worksheet.json",
    "data/actions/excel/advanced/insert_row_to_excel_worksheet.json",
    "data/actions/excel/advanced/lookup_range_in_excel_worksheet.json",
    "data/actions/excel/advanced/paste_cells_to_excel_worksheet.json",
    "data/actions/excel/advanced/read_formula_from_excel.json",
    "data/actions/excel/advanced/rename_excel_worksheet.json",
    "data/actions/excel/advanced/resize_columns_rows_in_excel_worksheet.json",
    "data/actions/excel/advanced/run_excel_macro.json",
    "data/actions/excel/advanced/select_cells_in_excel_worksheet.json",
    "data/actions/excel/advanced/set_color_of_cells_in_excel_worksheet.json",
    "data/actions/excel/attach_to_running_excel.json",
    "data/actions/excel/clear_cells_in_excel_worksheet.json",
    "data/actions/excel/clear_filters_in_excel_worksheet.json",
    "data/actions/excel/close_excel.json",
    "data/actions/excel/filter_cells_in_excel_worksheet.json",
    "data/actions/excel/get_active_cell_on_excel_worksheet.json",
    "data/actions/excel/get_column_name_on_excel_worksheet.json",
    "data/actions/excel/get_empty_cell.json",
    "data/actions/excel/get_first_free_column_row_from_excel_worksheet.json",
    "data/actions/excel/launch_excel.json",
    "data/actions/excel/read_from_excel_worksheet.json",
    "data/actions/excel/save_excel.json",
    "data/actions/excel/set_active_excel_worksheet.json",
    "data/actions/excel/sort_cells_in_excel_worksheet.json",
    "data/actions/excel/write_to_excel_worksheet.json",
    "data/actions/ftp/change_working_directory.json",
    "data/actions/ftp/close_connection.json",
    "data/actions/ftp/create_ftp_directory.json",
    "data/actions/ftp/delete_ftp_directory.json",
    "data/actions/ftp/delete_ftp_file.json",
    "data/actions/ftp/download_files_from_ftp.json",
    "data/actions/ftp/download_folders_from_ftp.json",
    "data/actions/ftp/invoke_ftp_command.json",
    "data/actions/ftp/list_ftp_directory.json",
    "data/actions/ftp/open_ftp_connection.json",
    "data/actions/ftp/open_secure_ftp_connection.json",
    "data/actions/ftp/rename_ftp_file.json",
    "data/actions/ftp/synchronize_directories.json",
    "data/actions/ftp/upload_files_to_ftp.json",
    "data/actions/ftp/upload_folders_to_ftp.json",
    "data/actions/run_flow/run_desktop_flow.json",
    "data/actions/testing/assert.json",
    "data/actions/testing/test_a_desktop_flow.json",
    "data/actions/variables/evaluate_power_fx_expression.json",
    "data/actions/word/attach_to_running_word.json",
    "data/actions/word/close_word.json",
    "data/actions/word/find_and_replace_words_in_word_document.json",
    "data/actions/word/insert_image_in_word_document.json",
    "data/actions/word/launch_word.json",
    "data/actions/word/read_from_word_document.json",
    "data/actions/word/save_word.json",
    "data/actions/word/write_to_word_document.json",
    "data/actions/ui_automation/close_window.json",
    "data/actions/ui_automation/drag_and_drop_ui_element_in_window.json",
    "data/actions/ui_automation/expand_collapse_tree_node_in_window.json",
    "data/actions/ui_automation/extract_data_from_table.json",
    "data/actions/ui_automation/extract_data_from_window.json",
    "data/actions/ui_automation/focus_text_field_in_window.json",
    "data/actions/ui_automation/focus_window.json",
    "data/actions/ui_automation/get_details_of_window.json",
    "data/actions/ui_automation/get_selected_checkboxes_in_window.json",
    "data/actions/ui_automation/get_selected_radio_button_in_window.json",
    "data/actions/ui_automation/get_ui_control.json",
    "data/actions/ui_automation/get_window.json",
    "data/actions/ui_automation/hover_mouse_over_ui_element_in_window.json",
    "data/actions/ui_automation/if_image.json",
    "data/actions/ui_automation/if_virtual_desktop_available.json",
    "data/actions/ui_automation/if_window.json",
    "data/actions/ui_automation/if_window_contains.json",
    "data/actions/ui_automation/move_window.json",
    "data/actions/ui_automation/press_button_in_window.json",
    "data/actions/ui_automation/resize_window.json",
    "data/actions/ui_automation/select_menu_option_in_window.json",
    "data/actions/ui_automation/select_radio_button_in_window.json",
    "data/actions/ui_automation/select_tab_in_window.json",
    "data/actions/ui_automation/set_checkbox_state_in_window.json",
    "data/actions/ui_automation/set_drop_down_list_value_in_window.json",
    "data/actions/ui_automation/set_window_state.json",
    "data/actions/ui_automation/set_window_visibility.json",
    "data/actions/ui_automation/take_screenshot_of_ui_element.json",
    "data/actions/ui_automation/use_desktop.json",
    "data/actions/ui_automation/wait_for_image.json",
    "data/actions/ui_automation/wait_for_virtual_desktop.json",
    "data/actions/ui_automation/wait_for_window.json",
    "data/actions/browser_automation/click_download_link_on_web_page.json",
    "data/actions/browser_automation/close_web_browser.json",
    "data/actions/browser_automation/create_new_tab.json",
    "data/actions/browser_automation/focus_text_field_on_web_page.json",
    "data/actions/browser_automation/get_details_of_web_page.json",
    "data/actions/browser_automation/get_web_control.json",
    "data/actions/browser_automation/go_to_web_page.json",
    "data/actions/browser_automation/hover_mouse_over_element_on_web_page.json",
    "data/actions/browser_automation/if_web_page_contains.json",
    "data/actions/browser_automation/launch_new_chrome.json",
    "data/actions/browser_automation/launch_new_firefox.json",
    "data/actions/browser_automation/launch_new_internet_explorer.json",
    "data/actions/browser_automation/launch_new_microsoft_edge.json",
    "data/actions/browser_automation/press_button_on_web_page.json",
    "data/actions/browser_automation/run_javascript_function_on_web_page.json",
    "data/actions/browser_automation/select_radio_button_on_web_page.json",
    "data/actions/browser_automation/set_check_box_state_on_web_page.json",
    "data/actions/browser_automation/set_drop_down_list_value_on_web_page.json",
    "data/actions/browser_automation/take_screenshot_of_web_page.json",
    "data/actions/ui_automation/click_ui_element_in_window.json",
    "data/actions/browser_automation/click_link_on_web_page.json",
    "data/actions/ui_automation/get_details_of_the_ui_element_in_window.json",
    "data/actions/browser_automation/get_details_of_element_on_web_page.json",
    "data/actions/ui_automation/populate_text_field_in_window.json",
    "data/actions/browser_automation/populate_text_field_on_web_page.json",
    "data/actions/ui_automation/wait_for_window_content.json",
    "data/actions/browser_automation/wait_for_web_page_content.json",
    "data/locales/en-US/actions/run_flow.json",
    "data/locales/en-US/actions/testing.json",
    "data/locales/en-US/actions/ui_automation.json",
    "data/locales/en-US/actions/browser_automation.json",
    "data/locales/en-US/actions/excel.json",
    "data/locales/en-US/actions/ftp.json",
    "data/locales/en-US/actions/word.json",
    "data/actions/cmd_session/close_cmd_session.json",
    "data/actions/cmd_session/open_cmd_session.json",
    "data/actions/cmd_session/read_from_cmd_session.json",
    "data/actions/cmd_session/wait_for_text_on_cmd_session.json",
    "data/actions/cmd_session/write_to_cmd_session.json",
    "data/actions/email/process_email_messages.json",
    "data/actions/email/retrieve_email_messages.json",
    "data/actions/email/send_email.json",
    "data/actions/ocr/extract_text_with_ocr.json",
    "data/actions/ocr/if_text_on_screen_ocr.json",
    "data/actions/ocr/wait_for_text_on_screen_ocr.json",
    "data/actions/terminal_emulation/close_terminal_session.json",
    "data/actions/terminal_emulation/get_text_from_terminal_session.json",
    "data/actions/terminal_emulation/move_cursor_on_terminal_session.json",
    "data/actions/terminal_emulation/open_terminal_session.json",
    "data/actions/terminal_emulation/search_for_text_on_terminal_session.json",
    "data/actions/terminal_emulation/send_key_to_terminal_session.json",
    "data/actions/terminal_emulation/set_text_on_terminal_session.json",
    "data/actions/terminal_emulation/wait_for_text_on_terminal_session.json",
    "data/actions/workstation/control_screen_saver.json",
    "data/actions/workstation/empty_recycle_bin.json",
    "data/actions/workstation/get_default_printer.json",
    "data/actions/workstation/get_screen_resolution.json",
    "data/actions/workstation/lock_workstation.json",
    "data/actions/workstation/log_off_user.json",
    "data/actions/workstation/play_sound.json",
    "data/actions/workstation/print_document.json",
    "data/actions/workstation/set_default_printer.json",
    "data/actions/workstation/set_screen_resolution.json",
    "data/actions/workstation/show_desktop.json",
    "data/actions/workstation/shutdown_computer.json",
    "data/actions/workstation/take_screenshot.json",
    "data/locales/en-US/actions/cmd_session.json",
    "data/locales/en-US/actions/email.json",
    "data/locales/en-US/actions/ocr.json",
    "data/locales/en-US/actions/terminal_emulation.json",
    "data/locales/en-US/actions/workstation.json",
    "__init__.py",
    "__main__.py",
    "authoring.py",
    "automation/__init__.py",
    "automation/authoring.py",
    "automation/canvas.py",
    "automation/clipboard.py",
    "automation/commands.py",
    "automation/console.py",
    "automation/debugging.py",
    "automation/diagnostics.py",
    "automation/environments.py",
    "automation/execution.py",
    "automation/functions.py",
    "automation/grids.py",
    "automation/inspection.py",
    "automation/interaction.py",
    "automation/library.py",
    "automation/lifecycle.py",
    "automation/navigation.py",
    "automation/panels.py",
    "automation/properties.py",
    "automation/reading.py",
    "automation/robot.py",
    "automation/runtime.py",
    "automation/selection.py",
    "automation/trees.py",
    "automation/uia.py",
    "automation/windows.py",
    "automation/worker.py",
    "automation/variables.py",
    "automation/workspace.py",
    "canvas.py",
    "catalog.py",
    "composition.py",
    "config_export.py",
    "console.py",
    "data/actions/clipboard/clear_clipboard_contents.json",
    "data/actions/clipboard/get_clipboard_text.json",
    "data/actions/clipboard/set_clipboard_text.json",
    "data/actions/compression/unzip_files.json",
    "data/actions/compression/zip_files.json",
    "data/actions/cryptography/decrypt_text_with_aes.json",
    "data/actions/cryptography/decrypt_to_file_with_aes.json",
    "data/actions/cryptography/encrypt_from_file_with_aes.json",
    "data/actions/cryptography/encrypt_text_with_aes.json",
    "data/actions/cryptography/hash_from_file.json",
    "data/actions/cryptography/hash_from_file_with_key.json",
    "data/actions/cryptography/hash_text.json",
    "data/actions/cryptography/hash_text_with_key.json",
    "data/actions/database/close_sql_connection.json",
    "data/actions/database/execute_sql_statement.json",
    "data/actions/database/open_sql_connection.json",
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
    "data/actions/mouse_and_keyboard/block_input.json",
    "data/actions/mouse_and_keyboard/get_keyboard_identifier.json",
    "data/actions/mouse_and_keyboard/get_mouse_position.json",
    "data/actions/mouse_and_keyboard/move_mouse.json",
    "data/actions/mouse_and_keyboard/move_mouse_to_image.json",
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
    "data/actions/scripting/run_net_script.json",
    "data/actions/scripting/run_powershell_script.json",
    "data/actions/scripting/run_python_script.json",
    "data/actions/scripting/run_vbscript.json",
    "data/actions/system/delete_windows_environment_variable.json",
    "data/actions/system/get_windows_environment_variable.json",
    "data/actions/system/if_process.json",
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
    "data/actions/variables/add_item_to_list.json",
    "data/actions/variables/clear_list.json",
    "data/actions/variables/convert_custom_object_to_json.json",
    "data/actions/variables/convert_json_to_custom_object.json",
    "data/actions/variables/create_new_list.json",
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
    "data/actions/variables/decrease_variable.json",
    "data/actions/variables/filter_list.json",
    "data/actions/variables/find_common_list_items.json",
    "data/actions/variables/generate_random_number.json",
    "data/actions/variables/increase_variable.json",
    "data/actions/variables/merge_lists.json",
    "data/actions/variables/remove_duplicate_items_from_list.json",
    "data/actions/variables/remove_item_from_list.json",
    "data/actions/variables/retrieve_data_table_column_into_list.json",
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
    "data/locales/en-US/actions/cryptography.json",
    "data/locales/en-US/actions/database.json",
    "data/locales/en-US/actions/date_time.json",
    "data/locales/en-US/actions/file.json",
    "data/locales/en-US/actions/flow_control.json",
    "data/locales/en-US/actions/folder.json",
    "data/locales/en-US/actions/http.json",
    "data/locales/en-US/actions/message_boxes.json",
    "data/locales/en-US/actions/mouse_and_keyboard.json",
    "data/locales/en-US/actions/pdf.json",
    "data/locales/en-US/actions/scripting.json",
    "data/locales/en-US/actions/system.json",
    "data/locales/en-US/actions/text.json",
    "data/locales/en-US/actions/variables.json",
    "data/locales/en-US/actions/windows_services.json",
    "data/locales/en-US/actions/xml.json",
    "data/locales/en-US/console.json",
    "data/locales/en-US/designer.json",
    "data/locales/pt-BR/console.json",
    "data/locales/pt-BR/designer.json",
    "deadlines.py",
    "debugging.py",
    "designer.py",
    "doctor.py",
    "editing.py",
    "emission.py",
    "environment.py",
    "execution.py",
    "explore.py",
    "installation.py",
    "lifecycle.py",
    "management.py",
    "models.py",
    "modes.py",
    "path_setup.py",
    "access.py",
    "policy.py",
    "regex_engine.py",
    "repository.py",
    "regex_tools.py",
    "resources.py",
    "robin.py",
    "expressions.py",
    "operands.py",
    "resolution.py",
    "serialization.py",
    "server.py",
    "sessions.py",
    "subflows.py",
    "view.py",
}

_DOCUMENTATION = {
    "docs/access-policies.md",
    "docs/architecture.md",
    "docs/automation.md",
    "docs/catalog.md",
    "docs/custom-forms.md",
    "docs/compatibility.md",
    "docs/configuration.md",
    "docs/database.md",
    "docs/excel.md",
    "docs/ftp.md",
    "docs/word.md",
    "docs/cmd.md",
    "docs/email.md",
    "docs/ocr.md",
    "docs/terminal-emulation.md",
    "docs/workstation.md",
    "docs/debugging.md",
    "docs/decisions/0001-single-python-distribution.md",
    "docs/decisions/0002-core-and-transport-separation.md",
    "docs/decisions/0003-data-driven-action-catalog.md",
    "docs/decisions/0004-strict-validation-at-external-boundaries.md",
    "docs/decisions/0005-native-designer-interaction.md",
    "docs/decisions/0006-persistent-windows-worker.md",
    "docs/decisions/0007-native-regex.md",
    "docs/decisions/0008-robin-authoring.md",
    "docs/decisions/0009-designer-catalog-paths.md",
    "docs/decisions/0010-localized-resources.md",
    "docs/decisions/0011-variant-emission.md",
    "docs/decisions/0012-operational-modes.md",
    "docs/expressions.md",
    "docs/decisions/0014-expression-boundaries.md",
    "docs/decisions/0015-local-access-policies.md",
    "docs/decisions/0013-local-launcher-setup.md",
    "docs/decisions/README.md",
    "docs/dotnet-script.md",
    "docs/dotnet/assemblies.md",
    "docs/dotnet/binary-data.md",
    "docs/dotnet/custom-objects.md",
    "docs/dotnet/data-tables.md",
    "docs/dotnet/data-types.md",
    "docs/dotnet/files-and-folders.md",
    "docs/dotnet/troubleshooting.md",
    "docs/engineering.md",
    "docs/installation.md",
    "docs/regex.md",
    "docs/serialization.md",
    "docs/tools.md",
    "docs/variables.md",
}

_EXAMPLES = {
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
}

_TESTS = {
    "tests/fixtures/authoring.json",
    "tests/fixtures/catalog/baseline.json",
    "tests/fixtures/catalog/partial.json",
    "tests/fixtures/classic_calls.json",
    "tests/fixtures/custom_forms.json",
    "tests/fixtures/database.json",
    "tests/fixtures/excel.json",
    "tests/fixtures/ftp.json",
    "tests/fixtures/word.json",
    "tests/fixtures/cmd_session.json",
    "tests/fixtures/email.json",
    "tests/fixtures/browser_automation.json",
    "tests/fixtures/ui_automation.json",
    "tests/fixtures/ocr.json",
    "tests/python/test_automation_actions.py",
    "docs/ui-automation.md",
    "docs/browser-automation.md",
    "tests/fixtures/terminal_emulation.json",
    "tests/fixtures/workstation.json",
    "tests/python/test_classic_calls.py",
    "tests/python/test_custom_forms.py",
    "tests/python/test_office_ftp.py",
    "tests/python/test_classic_actions.py",
    "tests/fixtures/data_table_actions.json",
    "tests/fixtures/desktop_actions.json",
    "tests/fixtures/dotnet_script.json",
    "tests/fixtures/native_actions.json",
    "tests/fixtures/regex.json",
    "tests/fixtures/text_programs.json",
    "tests/python/check_archives.py",
    "tests/python/check_install.py",
    "tests/python/check_installed_package.py",
    "tests/python/check_native_abi.py",
    "tests/python/check_offline.py",
    "tests/python/cli_startup.py",
    "tests/python/synthetic_designer.py",
    "tests/python/test_authoring.py",
    "tests/python/test_builder.py",
    "tests/python/test_canvas.py",
    "tests/python/test_catalog.py",
    "tests/python/test_cli.py",
    "tests/python/test_console.py",
    "tests/python/test_database.py",
    "tests/python/test_data_table_actions.py",
    "tests/python/test_deadlines.py",
    "tests/python/test_access.py",
    "tests/python/test_debugging.py",
    "tests/python/test_desktop_actions.py",
    "tests/python/test_docs.py",
    "tests/python/test_dotnet_script.py",
    "tests/python/test_editing.py",
    "tests/python/test_execution.py",
    "tests/python/test_explore.py",
    "tests/python/test_inspection.py",
    "tests/python/test_interaction.py",
    "tests/python/test_lifecycle.py",
    "tests/python/test_management.py",
    "tests/python/test_elements.py",
    "tests/python/test_output_variables.py",
    "tests/python/test_regex.py",
    "tests/python/test_serialization.py",
    "tests/python/test_expressions.py",
    "tests/python/test_sessions.py",
    "tests/python/test_setup.py",
    "tests/python/test_stdio.py",
    "tests/python/test_subflows.py",
    "tests/python/test_text.py",
    "tests/python/test_variables.py",
    "tests/python/test_view.py",
}

_NATIVE_SOURCES = {
    ".config/dotnet-tools.json",
    "Directory.Build.props",
    "docs/dotnet/assemblies.md",
    "docs/dotnet/binary-data.md",
    "docs/dotnet/custom-objects.md",
    "docs/dotnet/data-tables.md",
    "docs/dotnet/data-types.md",
    "docs/dotnet/files-and-folders.md",
    "docs/dotnet/troubleshooting.md",
    "global.json",
    "src/dotnet/RegexEngine/Contracts.cs",
    "src/dotnet/RegexEngine/NativeExports.cs",
    "src/dotnet/RegexEngine/RegexEngine.cs",
    "src/dotnet/RegexEngine/RegexEngine.csproj",
    "src/dotnet/RegexEngine/ReplacementProcessor.cs",
    "src/dotnet/RegexEngine/packages.lock.json",
    "tests/dotnet/RegexEngine.Tests/EngineTests.cs",
    "tests/dotnet/RegexEngine.Tests/RegexEngine.Tests.csproj",
    "tests/dotnet/RegexEngine.Tests/packages.lock.json",
}

_BUILD_AND_PROJECT_FILES = {
    ".editorconfig",
    ".gitignore",
    ".prettierrc.json",
    "CHANGELOG.md",
    "CONTRIBUTING.md",
    "README.md",
    "SECURITY.md",
    "hatch_build.py",
    "pyproject.toml",
    "server.json",
    "tools/__init__.py",
    "tools/catalog/__init__.py",
    "tools/catalog/__main__.py",
    "tools/catalog/compare.py",
    "tools/catalog/compiler.py",
    "tools/catalog/ingest.py",
    "tools/catalog/models.py",
    "tools/reference.py",
    "uv.lock",
}

_SDIST_FILES = (
    _DOCUMENTATION
    | _EXAMPLES
    | _TESTS
    | _NATIVE_SOURCES
    | _BUILD_AND_PROJECT_FILES
    | set(_LICENSES)
    | {"PKG-INFO"}
    | {"src/power_automate_mcp/" + path for path in _RUNTIME}
)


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
        helper = Path(__file__).resolve().with_name("check_native_abi.py")
        subprocess.run([sys.executable, "-I", helper, path], cwd=directory, check=True)


def _verify(names: list[str], expected: set[str]) -> None:
    actual = set(names)

    if len(actual) != len(names):
        raise ValueError("Duplicate archive entry")

    if actual != expected:
        unexpected = sorted(actual - expected)
        missing = sorted(expected - actual)
        raise ValueError(f"Unexpected files: {unexpected}, missing files: {missing}")


def _verify_license(metadata: bytes, license_text: bytes) -> None:
    headers = BytesHeaderParser().parsebytes(metadata)
    description = metadata.decode("utf-8").replace("\r\n", "\n").partition("\n\n")[2]
    readme = Path("README.md").read_text(encoding="utf-8")

    if headers.get("Description-Content-Type") != "text/markdown":
        raise ValueError("Unexpected README content type")

    project = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))["project"]
    marker = "<!-- mcp-name: io.github.diogotoporcov/power-automate-mcp -->"

    if (
        headers.get("Name") != project["name"]
        or headers.get("Version") != project["version"]
        or description.splitlines().count(marker) != 1
    ):
        raise ValueError("Unexpected package identity or Registry ownership")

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


def _verify_wheel(wheel: Path, release: str) -> None:
    windows = sys.platform == "win32"
    member = "power_automate_mcp/" + ("PadRegex.dll" if windows else "PadRegex.so")
    platforms = ["win_amd64"] if windows else ["linux_x86_64", "manylinux_2_39_x86_64"]
    tag = wheel.stem.removeprefix(release + "-")

    if tag not in {"py3-none-" + platform for platform in platforms}:
        raise ValueError("Unexpected wheel tag")

    runtime = {"power_automate_mcp/" + path for path in _RUNTIME}
    metadata = {
        f"{release}.dist-info/{name}"
        for name in ("WHEEL", "METADATA", "entry_points.txt", "RECORD")
    } | {f"{release}.dist-info/licenses/{path}" for path in _LICENSES}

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


def _verify_sdist(source: Path, release: str) -> None:
    if source.name != f"{release}.tar.gz":
        raise ValueError("Unexpected source distribution version")

    expected = {f"{release}/{path}" for path in _SDIST_FILES}
    allowed_dirs = {
        parent.as_posix()
        for name in expected
        for parent in PurePosixPath(name).parents
        if parent.parts
    }

    with tarfile.open(source, "r:gz") as archive:
        entries = archive.getmembers()

        if any(not (entry.isfile() or entry.isdir()) for entry in entries):
            raise ValueError("Unexpected source archive member type")

        directories = [entry.name for entry in entries if entry.isdir()]
        unexpected_dirs = set(directories) - allowed_dirs

        if len(directories) != len(set(directories)):
            raise ValueError("Duplicate archive directory")

        if unexpected_dirs:
            raise ValueError(f"Unexpected source directories: {sorted(unexpected_dirs)}")

        _verify([entry.name for entry in entries if entry.isfile()], expected)

        info = archive.extractfile(f"{release}/PKG-INFO")
        license_file = archive.extractfile(f"{release}/LICENSE")

        if info is None or license_file is None:
            raise ValueError("Missing source metadata or license")

        _verify_license(info.read(), license_file.read())

        for path in _SDIST_FILES - {"PKG-INFO"}:
            source_member = archive.extractfile(f"{release}/{path}")

            if source_member is None or source_member.read() != Path(path).read_bytes():
                raise ValueError(f"Source archive differs from checkout: {path}")


def main() -> None:
    """Require exactly the reviewed runtime files and public source material."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dist", nargs="?", type=Path, default=Path("dist"))
    parser.add_argument("--sdist-only", action="store_true", help="check without a wheel")
    args = parser.parse_args()

    project = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))["project"]
    release = f"power_automate_mcp-{project['version']}"
    (source,) = args.dist.glob("*.tar.gz")
    _verify_sdist(source, release)

    if not args.sdist_only:
        (wheel,) = args.dist.glob("power_automate_mcp-*.whl")
        _verify_wheel(wheel, release)


if __name__ == "__main__":
    main()
