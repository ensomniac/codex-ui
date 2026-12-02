// The WinGet and Scoop launchers carry the released wheel. uv provisions an
// isolated per-user Python on first use. Subsequent calls work offline.
package main

import (
	"crypto/sha256"
	_ "embed"
	"encoding/json"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"syscall"
	"time"
	"unsafe"
)

//go:embed package.whl
var wheel []byte
var version string

func provision(base string) error {
	id := fmt.Sprintf("%x", sha256.Sum256(wheel))
	ready := filepath.Join(base, "installed")
	installed := func() bool {
		value, err := os.ReadFile(ready)
		_, exeErr := os.Stat(filepath.Join(base, "runtime", "Scripts", "python.exe"))
		return err == nil && exeErr == nil && string(value) == id
	}
	if installed() {
		return nil
	}
	// Win32 mutex ownership belongs to an OS thread, not a goroutine.
	runtime.LockOSThread()
	defer runtime.UnlockOSThread()
	kernel := syscall.NewLazyDLL("kernel32.dll")
	name, err := syscall.UTF16PtrFromString("Local\\codex-ui-bootstrap-" + id)
	if err != nil {
		return err
	}
	mutex, _, lastErr := kernel.NewProc("CreateMutexW").Call(0, 0, uintptr(unsafe.Pointer(name)))
	if mutex == 0 {
		return lastErr
	}
	defer syscall.CloseHandle(syscall.Handle(mutex))
	result, err := syscall.WaitForSingleObject(syscall.Handle(mutex), 300000)
	if err != nil {
		return err
	}
	if result != 0 && result != 128 {
		return fmt.Errorf("runtime installation lock unavailable")
	}
	defer kernel.NewProc("ReleaseMutex").Call(mutex)
	if installed() {
		return nil
	}
	uv, err := exec.LookPath("uv.exe")
	if err != nil {
		return fmt.Errorf("first use requires uv; install it with winget install -e --id astral-sh.uv or scoop install uv")
	}
	if err = os.MkdirAll(base, 0700); err != nil {
		return err
	}
	pkg := filepath.Join(base, "ensomniac_codex_ui-"+version+"-py3-none-any.whl")
	if err = os.WriteFile(pkg, wheel, 0600); err != nil {
		return err
	}
	defer os.Remove(pkg)
	venv := filepath.Join(base, "runtime")
	python := filepath.Join(venv, "Scripts", "python.exe")
	setup := func(args ...string) error {
		cmd := exec.Command(uv, args...)
		cmd.Stdout, cmd.Stderr = os.Stderr, os.Stderr
		return cmd.Run()
	}
	if _, err = os.Stat(python); os.IsNotExist(err) {
		if err = setup("venv", "--allow-existing", "--python", "3.12", venv); err != nil {
			return err
		}
	}
	if err = setup("pip", "install", "--python", python, "--upgrade", pkg); err != nil {
		return err
	}
	return os.WriteFile(ready, []byte(id), 0600)
}

func main() {
	start := time.Now()
	root := os.Getenv("LOCALAPPDATA")
	base := filepath.Join(root, "codex-ui", "portable", version)
	var err error
	if root == "" {
		err = fmt.Errorf("LOCALAPPDATA is unavailable")
	} else {
		err = provision(base)
	}
	if err == nil {
		args := append([]string{"-I", "-m", "codex_ui"}, os.Args[1:]...)
		cmd := exec.Command(filepath.Join(base, "runtime", "Scripts", "python.exe"), args...)
		cmd.Stdin, cmd.Stdout, cmd.Stderr = os.Stdin, os.Stdout, os.Stderr
		err = cmd.Run()
		if err == nil {
			return
		}
		if failure, ok := err.(*exec.ExitError); ok {
			os.Exit(failure.ExitCode())
		}
	}
	var command string
	for _, arg := range os.Args[1:] {
		if arg != "--compact" {
			command = arg
			break
		}
	}
	json.NewEncoder(os.Stdout).Encode(map[string]any{"ok": false, "version": version, "schema_version": 1,
		"command": command, "duration_ms": time.Since(start).Milliseconds(),
		"error": map[string]string{"type": "BootstrapError", "message": err.Error()}})
	os.Exit(1)
}
