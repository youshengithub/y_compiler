# Y Language Tools

Open a saved Y file and run **Y: Open Compiler Lab** to see preprocessing, syntax, types, IR and native C side by side with the source. **Y: Record VM Replay in Compiler Lab** also runs the file in the teaching VM. Step forward or backward and inspect register values, stack slots and output after each instruction. These commands require a compiler with `yc learn` support.

Open a `.y` file to use completion, signature help, source navigation, the Outline view and compiler diagnostics. Use **Find All References** to locate uses across the workspace or **Rename Symbol** to rename a local variable, parameter, or function declared in the workspace. For debugging, choose **Y VM** and open a Y source file or configure a project in `launch.json`.

While the Y VM is paused, hover to inspect a variable or edit a scalar value in **Variables** or **Watch**. **Loaded Scripts** lists the Y files represented in the running program, including the included source files with executable statements.

Run **Y: Open Runtime Inspector** from the Command Palette during a Y VM or Windows Y Native debug session. Select a paused thread and stack frame to see its source location, variables, and Y slot ranges. Expand arrays and objects to inspect fields and elements, or select a storage block to read the raw words. The Windows native view shows the process address when the debugger can resolve it. Windows native debugging requires MSVC and the Microsoft C/C++ extension.

**Edit** changes a writable integer, boolean, or real local. On Windows native sessions, the compiler must provide write permission metadata, and editing is limited to direct scalar locals. In the VM, changed variables and open memory pages show their previous values when the same call pauses again. Use **Pin this pause** to compare against the values and raw pages already observed at a particular stop. **Find variables** searches the current page and expanded values by name, value or type, and **Changed since last pause** narrows the VM results. Use the page controls for larger scopes. Recently expanded variables stay open. Slots are relative to the selected VM thread. Select a waiting VM thread to see its known dependency chain and follow any thread in it. The inspector can pause, resume or step an individual VM thread while leaving other paused threads in place.

To try the VM view from a checkout, open the source file **examples/runtime_inspector.y** and set a breakpoint at the commented return in **add_charge**. Start a **Y VM** launch with the active file as the program. Open the inspector, switch between the workers, or select **process_order** to expand **charges**. Edit the worker whose **total** is **49** to **50**, then continue. The program prints **50** and **77** after the change.

Open **VM execution timeline** and choose **Start recording** to capture VM calls, returns, thread events, synchronization waits, pauses and resumes. Compare the events in rows by thread, then select a time marker to focus the list, or select an event to open its source. Bars show the intervals for captured waits and timed external calls. Dashed bars show partial intervals. Recording retains the most recent 256 events, including after the program exits. Enable **Host and DLL calls** before starting a recording to also collect the service or symbol names and call durations. **Export JSON…** saves the retained events locally with their recorded source locations.

For VM debugging of an `extern c` program, include `"vmLibraries": ["./numbers.dll"]` in its launch configuration. On Linux, use the corresponding shared library. Relative paths use the program's working directory.

Complete paths inside `#include` and use **Go to Definition** to open a resolved include file.

For an unresolved function or type, open **Quick Fix** to add an include the compiler can verify.

Inlay hints show the types Y inferred for `auto` variables, including array dimensions and callable signatures. VS Code's `editor.inlayHints.enabled` setting controls their display.

Choose **Y Native** when creating a launch configuration in **Run and Debug**, then press **F5**. The generated configuration selects the Visual Studio Windows Debugger on Windows and LLDB on other platforms. Set `"backend": "lldb"` to choose LLDB explicitly, and put `lldb-dap` on PATH or set `debugger` to its path. Existing `y-native` configurations can select the Windows debugger with `"backend": "visualStudio"`.

The Windows backend requires MSVC and the Microsoft C/C++ extension. A launch configuration can set `args`, `cwd`, `buildProfile`, `console`, and `stopOnEntry`. Entry stops occur at the native executable's entry point. Use a source breakpoint to stop at a specific Y statement. The Microsoft C/C++ debugger version 1.21.6 drops empty strings in `args`. To debug the active Y file directly, run **Y: Debug Native with Visual Studio**. Open **Y Locals** in **Run and Debug** to see the selected paused frame and expand arrays or objects. **Step Over** updates the values at the next stop. The C/C++ debugger's built-in **Variables** and **Watch** views use the generated native frame.

With a workspace folder open, save your Y changes and choose **Restart** in the debugger toolbar. The Windows backend rebuilds the program and loads the updated variable information before launching it again. A custom `postRestartTask` in your launch configuration takes precedence over the supplied rebuild task.

In a Windows Y native debug session, **F10**, **F11**, and **Shift+F11** step over, into, and out of Y source. The corresponding **Y: Step Over Source**, **Y: Step Into Source**, and **Y: Step Out of Source** commands also work from the Command Palette. Byte buffers and spans show their length and a hexadecimal preview in **Y Locals** for native debugging and **Variables** for VM debugging.

The extension uses the `yc` command from your development environment. To use an installed compiler through a specific Python interpreter, set `y.compiler.command` to that executable and `y.compiler.arguments` to `["-P", "-m", "ycompiler"]`. For a source checkout, set `y.compiler.arguments` to a list containing the absolute path of `main.py`.

When a project has an environment selected by `yc env use`, the extension uses it for language services, debugging, and project commands. Choose **Use configured compiler** in **Y: Select Project Environment** to switch back to the configured compiler.

Set `y.compiler.buildProfile` to use a named profile from `yproject.toml` for editor diagnostics, debugging and project tests. An explicit `buildProfile` in a debug configuration takes precedence.

The Command Palette includes **Y: Run Project**, **Y: Run Project Tests**, **Y: Watch Project Tests**, **Y: Check Native Toolchain**, **Y: Show Project Libraries** and **Y: Select Project Environment**. Build errors with source locations appear in Problems.

Use **Y: Restore Locked Environment** to choose a local compiler wheel or **Y: Restore Locked Libraries** to choose local library bundles. Both commands verify the selected files against the project's lock files.

Use **Y: Restore Locked Environment from Directory** to match a wheel by its hash within a release folder. **Y: Restore Locked Libraries from Registry** uses the mirror in the project's `[registry]` settings.

**Y: Check Library Updates** lists newer stable releases for the project's direct library bundles using the same mirror.

**Y: Restore Locked Project** restores the present environment and library locks in one task. For a fresh checkout, it can download the pinned compiler wheel from `registry.wheel_url`. Choose **Y: Restore Locked Project from Directory** to use a local folder containing the locked compiler wheel and library bundles without contacting the mirror.

Expand **Y Libraries** in Explorer to browse direct and transitive dependencies with their versions. Select a library to open its manifest, or right-click it and choose **Y: Explain Library Dependency** to see how it reached the project.

Open the **Testing** view to discover the cases in `yproject.toml`, run individual cases, and inspect their results. A case opens its source file. The test run uses the selected compiler environment and build profile.

Run `python editors/vscode/package_vsix.py` from the Y repository to generate the extension under `output/`. Install the resulting file with **Extensions → Install from VSIX**.
