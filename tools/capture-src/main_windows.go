// Capture one reviewed command in a dedicated Windows console. No listener or remote control.
package main

import (
	"bufio"
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"image"
	"image/color"
	"image/png"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"syscall"
	"time"
	"unsafe"
)

var user = syscall.NewLazyDLL("user32.dll")
var kernel = syscall.NewLazyDLL("kernel32.dll")
var gdi = syscall.NewLazyDLL("gdi32.dll")

func call(d *syscall.LazyDLL, n string, a ...uintptr) uintptr {
	v, _, _ := d.NewProc(n).Call(a...)
	return v
}
func wide(s string) *uint16 { p, _ := syscall.UTF16PtrFromString(s); return p }

type rect struct{ X, Y, R, B int32 }
type bitmapInfo struct {
	Size                   uint32
	W, H                   int32
	Planes, Bits           uint16
	Compression, ImageSize uint32
	X, Y                   int32
	Colors, Important      uint32
}
type job struct {
	Label, Out, Title string
	Args              []string
}
type report struct {
	Started, Ended, Command, Label string
	ExitCode                       int
	Screenshot                     bool
	Detail                         string
}

func capture(title string, name string) error {
	call(user, "SetProcessDPIAware")
	h := call(kernel, "GetConsoleWindow")
	if h == 0 || call(user, "IsWindowVisible", h) == 0 || call(user, "IsIconic", h) != 0 {
		return errors.New("dedicated console is hidden or minimized")
	}
	var buf [256]uint16
	call(user, "GetWindowTextW", h, uintptr(unsafe.Pointer(&buf[0])), 256)
	if !strings.Contains(syscall.UTF16ToString(buf[:]), title) {
		return errors.New("target title mismatch")
	}
	var cls [128]uint16
	call(user, "GetClassNameW", h, uintptr(unsafe.Pointer(&cls[0])), 128)
	if syscall.UTF16ToString(cls[:]) != "ConsoleWindowClass" {
		return errors.New("dedicated classic console missing")
	}
	var r rect
	if call(user, "GetWindowRect", h, uintptr(unsafe.Pointer(&r))) == 0 {
		return errors.New("window bounds unavailable")
	}
	w, ht := int(r.R-r.X), int(r.B-r.Y)
	if w < 120 || ht < 100 || w > 4800 || ht > 3200 {
		return errors.New("unexpected window size")
	}
	dc := call(user, "GetWindowDC", h)
	if dc == 0 {
		return errors.New("window DC unavailable")
	}
	defer call(user, "ReleaseDC", h, dc)
	mem := call(gdi, "CreateCompatibleDC", dc)
	defer call(gdi, "DeleteDC", mem)
	bmp := call(gdi, "CreateCompatibleBitmap", dc, uintptr(w), uintptr(ht))
	defer call(gdi, "DeleteObject", bmp)
	if mem == 0 || bmp == 0 {
		return errors.New("bitmap unavailable")
	}
	old := call(gdi, "SelectObject", mem, bmp)
	painted := call(user, "PrintWindow", h, mem, 2)
	if painted == 0 {
		painted = call(user, "PrintWindow", h, mem, 0)
	}
	call(gdi, "SelectObject", mem, old)
	if painted == 0 {
		return errors.New("window declined painting")
	}
	pix := make([]byte, w*ht*4)
	bi := bitmapInfo{Size: 40, W: int32(w), H: -int32(ht), Planes: 1, Bits: 32}
	if call(gdi, "GetDIBits", mem, bmp, 0, uintptr(ht), uintptr(unsafe.Pointer(&pix[0])), uintptr(unsafe.Pointer(&bi)), 0) != uintptr(ht) {
		return errors.New("incomplete bitmap")
	}
	img := image.NewRGBA(image.Rect(0, 0, w, ht))
	green, blue := 0, 0
	for i := 0; i < len(pix); i += 4 {
		red, g, b := pix[i+2], pix[i+1], pix[i]
		if int(g) > int(red)+42 && int(g) > int(b)+25 && g > 95 {
			green++
		}
		if int(b) > int(red)+48 && b > 105 {
			blue++
		}
		img.SetRGBA((i/4)%w, (i/4)/w, color.RGBA{red, g, b, 255})
	}
	if green < 18 || blue < 18 {
		return errors.New("console proof markers missing; no screenshot saved")
	}
	f, err := os.Create(name + ".part")
	if err != nil {
		return err
	}
	err = png.Encode(f, img)
	ce := f.Close()
	if err != nil {
		return err
	}
	if ce != nil {
		return ce
	}
	return os.Rename(name+".part", name)
}

var labelRE = regexp.MustCompile("^[a-zA-Z0-9_-]{1,48}$")
var metricRE = regexp.MustCompile(`^EVIDENCE [A-Za-z][A-Za-z0-9_-]{0,48}=[0-9]+([.][0-9]+)?( (ms|s|percent|events|requests))?$`)
var reviewed = regexp.MustCompile(`(?i)^(?:Terraform v[0-9.]+|Success! The configuration is valid[.]?|Apply complete! Resources: [0-9]+ added, [0-9]+ changed, [0-9]+ destroyed[.]|Destroy complete! Resources: [0-9]+ destroyed[.]|Plan: [0-9]+ to add, [0-9]+ to change, [0-9]+ to destroy[.]|No changes[.] Your infrastructure matches the configuration[.]|Microsoft Windows \[Version [0-9.]+\])$`)
var ansi = regexp.MustCompile("\x1b\\[[0-9;]*[a-zA-Z]")

func runInside(config string) int {
	b, err := os.ReadFile(config)
	if err != nil {
		return 2
	}
	var j job
	if json.Unmarshal(b, &j) != nil || len(j.Args) == 0 {
		return 2
	}
	call(kernel, "SetConsoleTitleW", uintptr(unsafe.Pointer(wide(j.Title))))
	stem := filepath.Join(j.Out, j.Label)
	f, err := os.Create(stem + ".log")
	if err != nil {
		return 2
	}
	defer f.Close()
	out := io.MultiWriter(os.Stdout, f)
	started := time.Now().UTC().Format(time.RFC3339Nano)
	fmt.Fprintln(out, "DKU | Infrastructure Design and Deployment")
	fmt.Fprintln(out, "Stage:", j.Label)
	fmt.Fprintln(out, "Started UTC:", started)
	fmt.Fprintln(out, "Executable:", filepath.Base(j.Args[0]))
	cmd := exec.Command(j.Args[0], j.Args[1:]...)
	cmd.Stdin = nil
	rd, wr, err := os.Pipe()
	if err != nil {
		return 2
	}
	cmd.Stdout = wr
	cmd.Stderr = wr
	exitCode := 0
	if err = cmd.Start(); err != nil {
		wr.Close()
		rd.Close()
		fmt.Fprintln(out, "Command unavailable or failed to start.")
		exitCode = 127
	} else {
		wr.Close()
		br := bufio.NewReaderSize(rd, 65536)
		suppressed := 0
		for {
			line, readErr := br.ReadString('\n')
			s := strings.TrimSpace(ansi.ReplaceAllString(line, ""))
			if reviewed.MatchString(s) || metricRE.MatchString(s) {
				fmt.Fprintln(out, s)
			} else if s != "" {
				suppressed++
			}
			if readErr != nil {
				break
			}
		}
		rd.Close()
		if e := cmd.Wait(); e != nil {
			exitCode = cmd.ProcessState.ExitCode()
		}
		fmt.Fprintln(out, "Other output lines omitted from submission:", suppressed)
	}
	ended := time.Now().UTC().Format(time.RFC3339Nano)
	fmt.Fprintln(out, "Command exit:", exitCode)
	fmt.Fprintln(out, "Ended UTC:", ended)
	std := os.Stdout.Fd()
	call(kernel, "SetConsoleTextAttribute", std, 10)
	fmt.Println("======== CAPTURE CHECK ========")
	call(kernel, "SetConsoleTextAttribute", std, 11)
	fmt.Println("======== END OF STAGE =========")
	call(kernel, "SetConsoleTextAttribute", std, 7)
	f.Sync()
	time.Sleep(650 * time.Millisecond)
	shotErr := capture(j.Title, stem+".png")
	details := "Captured dedicated native console."
	if shotErr != nil {
		details = shotErr.Error()
		fmt.Fprintln(out, "Capture:", details)
	}
	rep := report{started, ended, filepath.Base(j.Args[0]), j.Label, exitCode, shotErr == nil, details}
	rb, _ := json.MarshalIndent(rep, "", "  ")
	if err = os.WriteFile(stem+".json", rb, 0600); err != nil {
		return 2
	}
	if shotErr != nil {
		return 3
	}
	if exitCode != 0 {
		return 1
	}
	return 0
}

func outer(args []string) error {
	if len(args) < 2 || !labelRE.MatchString(args[0]) {
		return errors.New("usage: cmd-shot STAGE program [args ...]")
	}
	exe, e := os.Executable()
	if e != nil {
		return e
	}
	root := filepath.Dir(filepath.Dir(exe))
	out := filepath.Join(root, "evidence", "cmd", time.Now().UTC().Format("20060102T150405.000000000Z")+"-"+args[0])
	if e = os.MkdirAll(out, 0700); e != nil {
		return e
	}
	tmp, e := os.MkdirTemp("", "dku-cmdshot-")
	if e != nil {
		return e
	}
	defer os.RemoveAll(tmp)
	j := job{args[0], out, "DKU-Evidence-" + strconv.Itoa(os.Getpid()), args[1:]}
	js, _ := json.Marshal(j)
	conf := filepath.Join(tmp, "job.json")
	if e = os.WriteFile(conf, js, 0600); e != nil {
		return e
	}
	bat := filepath.Join(tmp, "run.cmd")
	if e = os.WriteFile(bat, []byte("@echo off\r\n\"%DKU_RECORDER%\" --inside \"%DKU_CONFIG%\"\r\nexit /b %errorlevel%\r\n"), 0600); e != nil {
		return e
	}
	sys := filepath.Join(os.Getenv("SystemRoot"), "System32")
	host := filepath.Join(sys, "conhost.exe")
	cmdexe := filepath.Join(sys, "cmd.exe")
	c := exec.Command(host)
	c.SysProcAttr = &syscall.SysProcAttr{CmdLine: `"` + host + `" "` + cmdexe + `" /d /q /c call "%DKU_BATCH%"`}
	c.Env = append(os.Environ(), "DKU_CONFIG="+conf, "DKU_RECORDER="+exe, "DKU_BATCH="+bat)
	err := c.Run()
	meta, readErr := os.ReadFile(filepath.Join(out, j.Label+".json"))
	if readErr != nil {
		return fmt.Errorf("no capture receipt from the dedicated console (%v); check evidence/cmd", err)
	}
	var result report
	if e = json.NewDecoder(bytes.NewReader(meta)).Decode(&result); e != nil {
		return e
	}
	fmt.Println("Evidence folder:", out)
	if !result.Screenshot {
		return errors.New(result.Detail)
	}
	if result.ExitCode != 0 {
		return fmt.Errorf("stage exited %d", result.ExitCode)
	}
	return nil
}
func main() {
	if len(os.Args) == 3 && os.Args[1] == "--inside" {
		os.Exit(runInside(os.Args[2]))
	}
	if err := outer(os.Args[1:]); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
