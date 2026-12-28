# Workstation actions

Read the display settings of the target session with `workstation.get_screen_resolution`. Request width and height in pixels, bit depth or refresh frequency as needed. The remote desktop can have different settings from the client. Use `workstation.get_default_printer` to retrieve the printer name as text.

## Choose a capture target

Choose `foreground_window` to limit a screenshot to the window in front. Verify focus immediately before capture. The default captures all screens and writes to the clipboard. Choose `select_screen` with `screen_to_capture` to restrict the monitor. To save a file, supply `store_screenshot_into`, `file` and the desired `image_format`.

Review any action that changes the printer, display, session or power state before importing a flow. In particular, `language_constructs.log_off_user` and `language_constructs.shutdown_computer` can end the current session. Keep these actions out of diagnostic programs.

This request reads the dimensions of monitor 1.

<!-- serialize:workstation -->

```json
{
  "actions": [
    {
      "action": "workstation.get_screen_resolution",
      "parameters": {
        "monitor_number": 1
      },
      "outputs": {
        "monitor_width": "Width",
        "monitor_height": "Height"
      }
    }
  ],
  "separator": "lf"
}
```

<!-- serialize:workstation -->

```text
Workstation.GetScreenResolution MonitorNumber: 1 MonitorWidth=> Width MonitorHeight=> Height
```
