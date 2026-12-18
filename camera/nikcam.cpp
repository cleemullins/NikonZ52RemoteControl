// nikcam: the only program that loads the Nikon SDK. One camera, one command at a time.
//
//   nikcam.exe SDK_BINARY_FOLDER LOG_FILE
//
// stdin   one command per line, tab separated:   ID <tab> COMMAND <tab> ARG ...      (UTF-8)
// stdout  packets: 'N' 'K' type 0, u32 length, payload
//           type 'J'  a JSON object: {"id":..,"ok":..} answers a command, {"event":..} is unsolicited
//           type 'F'  a live view frame: u32 JSON length, JSON (the frame's header), JPEG bytes
// stdin closing ends the program, so it never outlives its parent.
//
//   nikcam.exe mtp OPERATION [PARAMETER ...]        numbers, e.g.  nikcam.exe mtp 0x90C3 0
//
// Sends one command without data straight to the camera through Windows, WITHOUT loading the Nikon SDK, and prints
// the answer as one line of JSON. For what the SDK doesn't offer on this camera, such as deleting the pictures the
// camera still holds in its memory (0x90C3, parameter 0) after a transfer that never finished.
//
// Every SDK call is logged before it starts and after it returns, and each line goes straight to
// Windows, so the log shows what was in progress if the SDK takes this process down.
#include <windows.h>
#include <werapi.h>
#include <PortableDeviceApi.h>
#include <PortableDevice.h>
#include <WpdMtpExtensions.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <io.h>
#include <math.h>
#include <fcntl.h>
#include <atomic>
#include <condition_variable>
#include <map>
#include <mutex>
#include <string>
#include <thread>
#include <vector>
#include "Maid3d1.h"
#include "Maid3.h"

#pragma comment(lib, "PortableDeviceGUIDs.lib")
#pragma comment(lib, "ole32.lib")

using std::string;
using std::vector;

// ---------------------------------------------------------------- log
static HANDLE g_log = INVALID_HANDLE_VALUE;

static void logf(const char* fmt, ...) {
    char line[2048];
    SYSTEMTIME t;
    GetLocalTime(&t);
    int n = sprintf_s(line, "%04d-%02d-%02d %02d:%02d:%02d.%03d [%5lu] ", t.wYear, t.wMonth, t.wDay,
                      t.wHour, t.wMinute, t.wSecond, t.wMilliseconds, GetCurrentThreadId());
    va_list a;
    va_start(a, fmt);
    int m = _vsnprintf_s(line + n, sizeof line - n - 2, _TRUNCATE, fmt, a);
    va_end(a);
    n = m < 0 ? (int)strlen(line) : n + m;
    line[n++] = '\r';
    line[n++] = '\n';
    DWORD w;
    if (g_log != INVALID_HANDLE_VALUE) WriteFile(g_log, line, n, &w, NULL);
}

// ---------------------------------------------------------------- output
static HANDLE g_out;
static std::mutex g_outLock;

// Ends the process at once. A normal exit runs the SDK's cleanup, which can wait forever for its own threads.
static void quitNow(UINT code) {
    logf("QUIT  %u", code);
    TerminateProcess(GetCurrentProcess(), code);
}

static void sendAll(const void* p, size_t n) {
    const char* c = (const char*)p;
    while (n) {
        DWORD w = 0;
        if (!WriteFile(g_out, c, (DWORD)n, &w, NULL)) quitNow(3);          // the parent is gone
        c += w;
        n -= w;
    }
}

static void packet(char type, const string& head, const void* body = NULL, size_t bodyLen = 0) {
    std::lock_guard<std::mutex> l(g_outLock);
    char h[8] = {'N', 'K', type, 0};
    uint32_t len = (uint32_t)(head.size() + bodyLen);
    memcpy(h + 4, &len, 4);
    sendAll(h, 8);
    sendAll(head.data(), head.size());
    if (bodyLen) sendAll(body, bodyLen);
}

static string q(const string& s) {
    string o = "\"";
    char b[8];
    for (unsigned char c : s) {
        if (c == '"' || c == '\\') { o += '\\'; o += (char)c; }
        else if (c < 32) { sprintf_s(b, "\\u%04x", c); o += b; }
        else o += (char)c;
    }
    return o + "\"";
}

static string utf8(const wchar_t* w) {
    if (!w) return "";
    int n = WideCharToMultiByte(CP_UTF8, 0, w, -1, NULL, 0, NULL, NULL);
    string s(n ? n - 1 : 0, 0);
    if (n > 1) WideCharToMultiByte(CP_UTF8, 0, w, -1, &s[0], n, NULL, NULL);
    return s;
}

static std::wstring wide(const string& s) {
    int n = MultiByteToWideChar(CP_UTF8, 0, s.c_str(), -1, NULL, 0);
    std::wstring w(n ? n - 1 : 0, 0);
    if (n > 1) MultiByteToWideChar(CP_UTF8, 0, s.c_str(), -1, &w[0], n);
    return w;
}

static string num(double v) { char b[40]; sprintf_s(b, "%.10g", v); return b; }

// ---------------------------------------------------------------- SDK
static LPMAIDInitializeSDKProc pInit;
static LPMAIDFreeSDKProc pFree;
static LPMAIDConnectDeviceProc pConnect;
static LPMAIDDisconnectDeviceProc pDisconnect;
static LPMAIDStartLiveView pStartLV;
static LPMAIDStopLiveView pStopLV;
static LPMAIDGetLiveViewStatus pLVStatus;
static LPMAIDSetLoggingLevel pSetLog;
static LPMAIDStartShooting pShoot;
static LPMAIDGetCapability pGet;
static LPMAIDSetCapability pSet;
static LPMAIDEnumDevices pDevices;
static LPMAIDStartOperation pStart;
static LPMAIDSetImageVideoSavePath pSavePath;

static std::atomic<unsigned> g_seq{0};

template <class F> static int sdk(const string& what, F f) {
    unsigned n = ++g_seq;
    logf("CALL  #%u %s", n, what.c_str());
    ULONGLONG t = GetTickCount64();
    int r = (int)f();
    logf("DONE  #%u result %d, %llu ms", n, r, GetTickCount64() - t);
    return r;
}

struct Cap { ULONG id, type, ops; string name; };
static std::mutex g_capLock;
static std::map<ULONG, Cap> g_caps;
static bool g_connected = false;

// Signals from the SDK's threads to the command thread.
static std::mutex g_sigLock;
static std::condition_variable g_sig;
static vector<string> g_saved;
static int g_captureComplete = 0, g_captureFailed = 0;

static void storeCap(const NkMAIDCapInfo* c, bool opsOnly) {
    std::lock_guard<std::mutex> l(g_capLock);
    Cap& k = g_caps[c->ulID];
    k.id = c->ulID;
    k.ops = c->ulOperations;
    if (!opsOnly || k.name.empty()) {
        k.type = c->ulType;
        k.name = string((const char*)c->szDescription, strnlen((const char*)c->szDescription, 256));
        if (k.name.rfind("kNkMAIDCapability_", 0) == 0) k.name = k.name.substr(18);
    }
}

static string capName(ULONG id) {
    std::lock_guard<std::mutex> l(g_capLock);
    auto i = g_caps.find(id);
    return i == g_caps.end() ? std::to_string(id) : i->second.name;
}

static void* CALLBACK onAlloc(size_t n) { return malloc(n); }
static void CALLBACK onFree(void* p) { free(p); }

static void CALLBACK onEvent(NKREF, ULONG ev, NKPARAM data) {
    string extra;
    switch (ev) {
    case kNkMAIDEvent_CapChange:
    case kNkMAIDEvent_CapChangeOperationOnly:
        if (!data) return;
        storeCap((NkMAIDCapInfo*)data, ev == kNkMAIDEvent_CapChangeOperationOnly);
        logf("EVENT %lu capability changed: %s", ev, capName(((NkMAIDCapInfo*)data)->ulID).c_str());
        free((void*)data);
        return;
    case kNkMAIDEvent_CapChangeValueOnly: {
        string n = capName((ULONG)data);
        logf("EVENT %lu value changed: %s", ev, n.c_str());
        packet('J', "{\"event\":\"value\",\"name\":" + q(n) + "}");
        return;
    }
    case kNkMAIDEvent_ImageSaved: {
        string p = utf8((const wchar_t*)data);
        logf("EVENT %lu image saved: %s", ev, p.c_str());
        free((void*)data);
        { std::lock_guard<std::mutex> l(g_sigLock); g_saved.push_back(p); }
        g_sig.notify_all();
        packet('J', "{\"event\":\"saved\",\"path\":" + q(p) + "}");
        return;
    }
    case kNkMAIDEvent_CaptureComplete: {
        { std::lock_guard<std::mutex> l(g_sigLock); g_captureComplete++; }
        g_sig.notify_all();
        break;
    }
    case kNkMAIDEvent_StorageFull_ImageNotSaved:
    case kNkMAIDEvent_AcquireFailed_ImageNotSaved: {
        { std::lock_guard<std::mutex> l(g_sigLock); g_captureFailed = (int)ev; }
        g_sig.notify_all();
        break;
    }
    }
    logf("EVENT %lu data %llu", ev, (unsigned long long)data);
    packet('J', "{\"event\":\"sdk\",\"code\":" + std::to_string(ev) + ",\"data\":" + std::to_string((unsigned long long)data) + "}");
}

static ULONG CALLBACK onUIRequest(NKREF, LPNkMAIDUIRequestInfo r) {
    logf("SDK ASKS type %lu: %s / %s", r->ulType, r->lpPrompt ? (const char*)r->lpPrompt : "", r->lpDetail ? (const char*)r->lpDetail : "");
    return r->ulDefault;
}
static void CALLBACK onProgress(ULONG, ULONG, NKREF, ULONG, ULONG) {}
static NKERROR CALLBACK onData(NKREF, LPVOID, LPVOID) { return kNkMAIDResult_NoError; }

// ---------------------------------------------------------------- live view: only the newest frame is kept
static std::mutex g_lvLock;
static std::condition_variable g_lvSig;
static NkMAIDLiveViewData* g_frame = NULL;
static ULONGLONG g_frameTick = 0;
static unsigned g_frameNo = 0, g_frameSent = 0;
static bool g_quit = false;

struct FrameNote { ULONGLONG tick; ULONG bytes; };      // stays in the memory dump if the process crashes
static FrameNote g_recent[256];

static void freeFrame(NkMAIDLiveViewData* f) {
    if (!f) return;
    free(f->pImageData);
    free(f);
}

static NKERROR CALLBACK onFrame(NKREF, LPNkMAIDLiveViewData f) {
    static ULONGLONG t0 = 0, last = 0, gap = 0;
    static unsigned n = 0;
    if (!f) return kNkMAIDResult_NoError;
    if (!f->ulLvImageSize || !f->pImageData) { freeFrame(f); return kNkMAIDResult_NoError; }
    ULONGLONG now = GetTickCount64();
    if (last && now - last > gap) gap = now - last;
    if (!last || now - last > 500) logf("LIVE  frame after %llu ms", last ? now - last : 0);
    last = now;
    n++;
    if (!t0) t0 = now;
    if (now - t0 >= 10000) {
        logf("LIVE  %u frames in %.1f s (%.1f fps), longest gap %llu ms", n, (now - t0) / 1000.0, n * 1000.0 / (now - t0), gap);
        t0 = now; n = 0; gap = 0;
    }
    NkMAIDLiveViewData* old;
    {
        std::lock_guard<std::mutex> l(g_lvLock);
        g_recent[g_frameNo % 256] = {now, f->ulLvImageSize};
        g_frameNo++;
        g_frameTick = now;
        old = g_frame;
        g_frame = f;
    }
    freeFrame(old);
    g_lvSig.notify_one();
    return kNkMAIDResult_NoError;
}

static void frameSender() {
    for (;;) {
        NkMAIDLiveViewData* f;
        unsigned no;
        {
            std::unique_lock<std::mutex> l(g_lvLock);
            g_lvSig.wait(l, [] { return g_frame || g_quit; });
            if (g_quit) return;
            f = g_frame;
            g_frame = NULL;
            no = g_frameNo;
        }
        const NKMAIDLiveViewHeader& h = f->stLiveViewHeader;
        char j[700];
        sprintf_s(j, "{\"n\":%u,\"total\":[%u,%u],\"area\":[%u,%u],\"centre\":[%u,%u],\"jpeg\":[%u,%u],"
                  "\"af_size\":[%u,%u],\"af_centre\":[%u,%u],\"focused\":%d,\"af_drive\":%d,\"af_enable\":%d,"
                  "\"rotation\":%d,\"temperature\":%d,\"time_left\":%u}", no,
                  h.m_TotalW.uiSize, h.m_TotalH.uiSize, h.m_DispAreaW.uiSize, h.m_DispAreaH.uiSize,
                  h.m_DispCenterW.uiSize, h.m_DispCenterH.uiSize, h.m_JpegW.uiSize, h.m_JpegH.uiSize,
                  h.m_AFFrameSizeW.uiSize, h.m_AFFrameSizeH.uiSize, h.m_AFCenterW.uiSize, h.m_AFCenterH.uiSize,
                  h.m_cFocused, h.m_cAFDriveStatus, h.m_cAFEnable, h.m_cRotation, h.m_cPictureTakingTemperatureStatus,
                  h.m_TimeRemain.uiSize);
        uint32_t jl = (uint32_t)strlen(j);
        // The SDK hands over its whole buffer (about 700 KB): send only up to the JPEG's end marker.
        const unsigned char* d = (const unsigned char*)f->pImageData;
        size_t n = f->ulLvImageSize;
        while (n > 2 && !(d[n - 2] == 0xFF && d[n - 1] == 0xD9)) n--;
        packet('F', string((char*)&jl, 4) + j, d, n > 2 ? n : f->ulLvImageSize);
        g_frameSent++;
        freeFrame(f);
    }
}

// ---------------------------------------------------------------- capability values
static void freeValue(void* p, eNkMAIDDataType t) {
    if (!p) return;
    if (t == kNkMAIDDataType_EnumPtr) free(((NkMAIDEnum*)p)->pData);
    if (t == kNkMAIDDataType_ArrayPtr) free(((NkMAIDArray*)p)->pData);
    free(p);
}

static string elements(ULONG type, ULONG count, int bytes, const void* data) {
    string o = "[";
    const char* c = (const char*)data;
    if (!data) return "null";
    if (type == kNkMAIDArrayType_PackedString) {
        for (ULONG i = 0; i < count;) {
            string s(c + i, strnlen(c + i, count - i));
            if (i) o += ",";
            o += q(s);
            i += (ULONG)s.size() + 1;
        }
        return o + "]";
    }
    for (ULONG i = 0; i < count; i++) {
        if (i) o += ",";
        const char* e = c + (size_t)i * bytes;
        if (type == kNkMAIDArrayType_String) o += q(string(e, strnlen(e, bytes)));
        else if (type == kNkMAIDArrayType_Float) o += num(*(double*)e);
        else if (type == kNkMAIDArrayType_Integer) o += std::to_string(bytes == 1 ? *(int8_t*)e : bytes == 2 ? *(int16_t*)e : *(int32_t*)e);
        else if (bytes == 1 || bytes == 2 || bytes == 4) o += std::to_string(bytes == 1 ? *(uint8_t*)e : bytes == 2 ? *(uint16_t*)e : *(uint32_t*)e);
        else return "null";
    }
    return o + "]";
}

static string describe(const void* p, eNkMAIDDataType t, bool withChoices) {
    switch (t) {
    case kNkMAIDDataType_BooleanPtr: return string("\"type\":\"bool\",\"value\":") + (*(uint8_t*)p ? "true" : "false");
    case kNkMAIDDataType_IntegerPtr: return "\"type\":\"int\",\"value\":" + std::to_string(*(SLONG*)p);
    case kNkMAIDDataType_UnsignedPtr: return "\"type\":\"unsigned\",\"value\":" + std::to_string(*(ULONG*)p);
    case kNkMAIDDataType_FloatPtr: return "\"type\":\"float\",\"value\":" + num(*(double*)p);
    case kNkMAIDDataType_PointPtr: return "\"type\":\"point\",\"value\":[" + std::to_string(((NkMAIDPoint*)p)->x) + "," + std::to_string(((NkMAIDPoint*)p)->y) + "]";
    case kNkMAIDDataType_SizePtr: return "\"type\":\"size\",\"value\":[" + std::to_string(((NkMAIDSize*)p)->w) + "," + std::to_string(((NkMAIDSize*)p)->h) + "]";
    case kNkMAIDDataType_StringPtr: return "\"type\":\"string\",\"value\":" + q(string((char*)p, strnlen((char*)p, 256)));
    case kNkMAIDDataType_RangePtr: {
        const NkMAIDRange* r = (const NkMAIDRange*)p;
        double v = r->ulSteps < 2 ? r->lfValue : r->lfLower + r->ulValueIndex * (r->lfUpper - r->lfLower) / (r->ulSteps - 1);
        return "\"type\":\"range\",\"value\":" + num(v) + ",\"min\":" + num(r->lfLower) + ",\"max\":" + num(r->lfUpper) + ",\"steps\":" + std::to_string(r->ulSteps);
    }
    case kNkMAIDDataType_EnumPtr: {
        const NkMAIDEnum* e = (const NkMAIDEnum*)p;
        string o = "\"type\":\"enum\",\"index\":" + std::to_string(e->ulValue);
        if (withChoices) o += ",\"element_type\":" + std::to_string(e->ulType) + ",\"choices\":" + elements(e->ulType, e->ulElements, e->wPhysicalBytes, e->pData);
        return o;
    }
    default: return "\"type\":\"other\",\"code\":" + std::to_string((int)t);
    }
}

// ---------------------------------------------------------------- commands
struct Fail { int code; string text; };

static void check(int r, const string& what) {
    if (r != kNkMAIDResult_NoError) throw Fail{r, what + " failed"};
}

static string plain(const string& s) {              // "Shutter Speed" and "ShutterSpeed" are the same name
    string o;
    for (unsigned char c : s) if (isalnum(c)) o += (char)tolower(c);
    return o;
}

static Cap findCap(const string& s) {
    std::lock_guard<std::mutex> l(g_capLock);
    const Cap* best = NULL;
    string want = plain(s);
    for (auto& k : g_caps) {
        const Cap& c = k.second;
        if (std::to_string(c.id) == s) return c;
        // The SDK uses some names twice: prefer a value over an action, then the one that allows more.
        if (plain(c.name) == want && (!best || (best->type == kNkMAIDCapType_Process && c.type != kNkMAIDCapType_Process) ||
                                      (best->type != kNkMAIDCapType_Process && c.type != kNkMAIDCapType_Process && c.ops > best->ops && best->ops < 4)))
            best = &c;
    }
    if (!best) throw Fail{-1, "this camera has no setting called " + s};
    return *best;
}

static string getValue(const Cap& c, bool choices) {
    void* p = NULL;
    eNkMAIDDataType t = kNkMAIDDataType_Null;
    string out;
    if (choices && (c.ops & kNkMAIDCapOperation_GetArray)) {
        int r = sdk("GetCapability choices " + c.name, [&] { return pGet(c.id, kNkSDKGetSettingSupportedValueArray, p, t); });
        if (r == 0 && p) out = describe(p, t, true);
        freeValue(p, t);
        p = NULL;
        if (!out.empty()) return out;
    }
    int r = sdk("GetCapability " + c.name, [&] { return pGet(c.id, kNkSDKGetSettingValue, p, t); });
    if (r || !p) { freeValue(p, t); throw Fail{r, "reading " + c.name + " failed"}; }
    out = describe(p, t, choices);
    logf("VALUE %s %.300s", c.name.c_str(), out.c_str());
    freeValue(p, t);
    return out;
}

static void setValue(const Cap& c, const string& v) {
    int r = 0;
    string what = "SetCapability " + c.name + " = " + v;
    switch (c.type) {
    case kNkMAIDCapType_Enum: {
        NkMAIDEnum e = {0};
        void* p = NULL;
        eNkMAIDDataType t = kNkMAIDDataType_Null;
        r = sdk("GetCapability " + c.name, [&] { return pGet(c.id, kNkSDKGetSettingValue, p, t); });
        if (r || !p || t != kNkMAIDDataType_EnumPtr) { freeValue(p, t); throw Fail{r, "reading " + c.name + " failed"}; }
        e = *(NkMAIDEnum*)p;
        freeValue(p, t);
        e.ulValue = strtoul(v.c_str(), NULL, 10);           // an index into the choices
        e.pData = NULL;
        r = sdk(what, [&] { return pSet(c.id, &e, kNkMAIDDataType_EnumPtr); });
        break;
    }
    case kNkMAIDCapType_Range: {
        void* p = NULL;
        eNkMAIDDataType t = kNkMAIDDataType_Null;
        r = sdk("GetCapability " + c.name, [&] { return pGet(c.id, kNkSDKGetSettingValue, p, t); });
        if (r || !p || t != kNkMAIDDataType_RangePtr) { freeValue(p, t); throw Fail{r, "reading " + c.name + " failed"}; }
        NkMAIDRange g = *(NkMAIDRange*)p;
        freeValue(p, t);
        double x = atof(v.c_str());
        if (x < g.lfLower || x > g.lfUpper) throw Fail{-1, c.name + " must be " + num(g.lfLower) + " to " + num(g.lfUpper)};
        if (g.ulSteps < 2) g.lfValue = x;
        else g.ulValueIndex = (ULONG)((x - g.lfLower) * (g.ulSteps - 1) / (g.lfUpper - g.lfLower) + 0.5);
        r = sdk(what, [&] { return pSet(c.id, &g, kNkMAIDDataType_RangePtr); });
        break;
    }
    case kNkMAIDCapType_Boolean: {
        unsigned char b = v == "1" || v == "true";
        r = sdk(what, [&] { return pSet(c.id, &b, kNkMAIDDataType_BooleanPtr); });
        break;
    }
    case kNkMAIDCapType_Integer: {
        SLONG n = atol(v.c_str());
        r = sdk(what, [&] { return pSet(c.id, &n, kNkMAIDDataType_IntegerPtr); });
        break;
    }
    case kNkMAIDCapType_Unsigned: {
        ULONG n = strtoul(v.c_str(), NULL, 10);
        r = sdk(what, [&] { return pSet(c.id, &n, kNkMAIDDataType_UnsignedPtr); });
        break;
    }
    case kNkMAIDCapType_Point: {                            // "x,y"
        NkMAIDPoint pt = {0, 0};
        if (sscanf_s(v.c_str(), "%d,%d", &pt.x, &pt.y) != 2) throw Fail{-1, c.name + " needs x,y"};
        r = sdk(what, [&] { return pSet(c.id, &pt, kNkMAIDDataType_PointPtr); });
        break;
    }
    default: throw Fail{-1, c.name + " can't be set by this program"};
    }
    check(r, "setting " + c.name);
}

static string autofocusAt(long x, long y, int timeoutMs) {
    Cap area = findCap("ContrastAFArea"), af = findCap("ContrastAF");
    NkMAIDPoint pt = {(SLONG)x, (SLONG)y};
    check(sdk("SetCapability ContrastAFArea = " + std::to_string(x) + "," + std::to_string(y),
              [&] { return pSet(area.id, &pt, kNkMAIDDataType_PointPtr); }), "moving the focus point");
    ULONG v = kNkMAIDContrastAF_Start;
    check(sdk("SetCapability ContrastAF = start", [&] { return pSet(af.id, &v, kNkMAIDDataType_UnsignedPtr); }), "starting autofocus");
    ULONGLONG t0 = GetTickCount64();
    for (;;) {
        Sleep(50);
        void* p = NULL;
        eNkMAIDDataType t = kNkMAIDDataType_Null;
        int r = sdk("GetCapability ContrastAF", [&] { return pGet(af.id, kNkSDKGetSettingValue, p, t); });
        ULONG s = !r && p && t == kNkMAIDDataType_UnsignedPtr ? *(ULONG*)p : kNkMAIDContrastAF_Busy;
        freeValue(p, t);
        logf("AF    state %lu", s);
        if (s != kNkMAIDContrastAF_Busy)
            return string("\"focused\":") + (s == kNkMAIDContrastAF_OK ? "true" : "false") + ",\"state\":" + std::to_string(s) +
                   ",\"ms\":" + std::to_string(GetTickCount64() - t0);
        if (GetTickCount64() - t0 > (ULONGLONG)timeoutMs) {
            v = kNkMAIDContrastAF_Stop;
            sdk("SetCapability ContrastAF = stop", [&] { return pSet(af.id, &v, kNkMAIDDataType_UnsignedPtr); });
            throw Fail{-1, "autofocus did not finish in time"};
        }
    }
}

// The SDK answers as soon as the camera has accepted a move, while the lens is still moving. This waits for the
// camera to say that it has finished, and returns how the move ended.
// Asking too often is a risk in itself (each command is a chance for the SDK to fail), so sleep first, for about as
// long as the work should take.
static int waitReady(int firstMs, int timeoutMs) {
    Cap ready = findCap("DeviceReady");
    ULONGLONG t0 = GetTickCount64();
    Sleep(firstMs);
    for (;;) {
        int r = sdk("StartOperation DeviceReady", [&] { return pStart(ready.id, NULL, NULL); });
        if (r != kNkMAIDResult_DeviceBusy) return r;
        if (GetTickCount64() - t0 > (ULONGLONG)timeoutMs) throw Fail{r, "the camera was still busy after " + std::to_string(timeoutMs) + " ms"};
        Sleep(25);
    }
}

// Moves the focus by a number of drive steps. Reaching the end of the lens's travel isn't an error: "end" says so.
static string moveFocus(bool nearer, long steps) {
    Cap size = findCap("MFDriveStep"), drive = findCap("MFDrive");
    setValue(size, std::to_string(steps));
    ULONG dir = nearer ? kNkMAIDMFDrive_InfinityToClosest : kNkMAIDMFDrive_ClosestToInfinity;
    ULONGLONG t0 = GetTickCount64();
    int r = sdk(string("SetCapability MFDrive ") + (nearer ? "nearer " : "further ") + std::to_string(steps),
                [&] { return pSet(drive.id, &dir, kNkMAIDDataType_UnsignedPtr); });
    if (r == kNkMAIDResult_NoError) r = waitReady(min(200, 30 + (int)(5 * sqrt((double)steps))), 15000);        // measured: 10 steps 47 ms, 200 120 ms, 500 160 ms
    if (r != kNkMAIDResult_NoError && r != kNkMAIDResult_MFDriveEnd) throw Fail{r, "moving the focus failed"};
    return string("\"end\":") + (r == kNkMAIDResult_MFDriveEnd ? "true" : "false") + ",\"ms\":" + std::to_string(GetTickCount64() - t0);
}

static string capture(const string& folder, bool af, int timeoutMs) {
    { std::lock_guard<std::mutex> l(g_sigLock); g_saved.clear(); g_captureComplete = g_captureFailed = 0; }
    std::wstring w = wide(folder);
    if (w.size() >= 1024) throw Fail{-1, "the folder name is too long"};
    MAIDShootingStructure* s = (MAIDShootingStructure*)calloc(1, sizeof(MAIDShootingStructure));
    s->ShootingType = kNkSDKShootingTypeSingle;
    s->bAutoFocus = af;
    wcscpy_s(s->ImageSavePath, w.c_str());
    ULONGLONG t0 = GetTickCount64();
    int r = sdk("StartShooting single, autofocus " + string(af ? "on" : "off") + ", " + folder, [&] { return pShoot(*s, NULL, NULL); });
    free(s);
    check(r, "taking the picture");
    std::unique_lock<std::mutex> l(g_sigLock);
    bool done = g_sig.wait_for(l, std::chrono::milliseconds(timeoutMs), [] { return g_captureFailed || (g_captureComplete && !g_saved.empty()); });
    if (g_captureFailed) throw Fail{g_captureFailed, "the camera reported that the picture was not saved"};
    if (!done) throw Fail{-1, g_saved.empty() ? "no picture arrived in time" : "the camera did not report that the capture was complete"};
    string o = "\"files\":[";
    for (size_t i = 0; i < g_saved.size(); i++) o += (i ? "," : "") + q(g_saved[i]);
    return o + "],\"ms\":" + std::to_string(GetTickCount64() - t0);
}

static string listDevices() {
    LPNkMAIDEnumDevices d = NULL;
    check(sdk("EnumDevices", [&] { return pDevices(d, NULL, NULL); }), "listing cameras");
    string o = "\"devices\":[";
    for (ULONG i = 0; d && d->pDeviceData && i < d->ulElements; i++) {
        const NkMAIDDeviceInfo& v = d->pDeviceData[i];
        o += string(i ? "," : "") + "{\"id\":" + std::to_string(v.ID) + ",\"name\":" + q(string(v.Name, strnlen(v.Name, 64))) +
             ",\"available\":" + (v.Availability ? "true" : "false") + ",\"used_by_pid\":" + std::to_string(v.ulConnectedPID) +
             ",\"version\":" + q(string(v.Version, strnlen(v.Version, 64))) + "}";
    }
    if (d) { free(d->pDeviceData); free(d); }
    return o + "]";
}

static string run(const vector<string>& a) {
    const string& c = a[1];
    auto arg = [&](size_t i) -> string { if (a.size() <= i + 1) throw Fail{-1, c + ": missing argument"}; return a[i + 1]; };
    if (c == "ping") return "\"pid\":" + std::to_string(GetCurrentProcessId()) + ",\"connected\":" + (g_connected ? "true" : "false");
    if (c == "devices") return listDevices();
    if (c == "connect") {
        LPNkMAIDEnumCapInfo info = NULL;
        ULONG id = strtoul(arg(1).c_str(), NULL, 10);
        check(sdk("ConnectDevice " + arg(1), [&] { return pConnect(id, &info); }), "connecting");
        for (ULONG i = 0; info && i < info->ulCapCount; i++) storeCap(&info->pCapArray[i], false);
        if (info) { free(info->pCapArray); free(info); }
        g_connected = true;
        std::lock_guard<std::mutex> l(g_capLock);
        return "\"settings\":" + std::to_string(g_caps.size());
    }
    if (c == "disconnect") {
        int r = sdk("DisconnectDevice", [&] { return pDisconnect(); });
        g_connected = false;
        { std::lock_guard<std::mutex> l(g_capLock); g_caps.clear(); }
        check(r, "disconnecting");
        return "";
    }
    if (c == "caps") {
        std::lock_guard<std::mutex> l(g_capLock);
        string o = "\"caps\":[";
        bool first = true;
        for (auto& k : g_caps) {
            o += string(first ? "" : ",") + "{\"id\":" + std::to_string(k.first) + ",\"name\":" + q(k.second.name) + ",\"type\":" +
                 std::to_string(k.second.type) + ",\"ops\":" + std::to_string(k.second.ops) + "}";
            first = false;
        }
        return o + "]";
    }
    if (c == "get") return getValue(findCap(arg(1)), false);
    if (c == "choices") return getValue(findCap(arg(1)), true);
    if (c == "set") { setValue(findCap(arg(1)), arg(2)); return ""; }
    if (c == "lvstart") {
        // After a crash the camera can still be in the old session's live view, and the SDK then refuses to start it.
        eNkMAIDLVStatus s = eNkMAIDLVStatus_OFF;
        if (sdk("GetLiveViewStatus", [&] { return pLVStatus(s); }) == 0 && s == eNkMAIDLVStatus_ON_RemoteLV) {
            logf("NOTE  live view was already on: stopping it first");
            sdk("StopLiveView", [&] { return pStopLV(NULL, NULL); });
            for (int i = 0; i < 40; i++) {
                Sleep(50);
                if (sdk("GetLiveViewStatus", [&] { return pLVStatus(s); }) == 0 && s != eNkMAIDLVStatus_ON_RemoteLV) break;
            }
        }
        check(sdk("StartLiveView", [&] { return pStartLV(NULL, NULL); }), "starting live view");
        return "";
    }
    if (c == "lvstop") { check(sdk("StopLiveView", [&] { return pStopLV(NULL, NULL); }), "stopping live view"); return ""; }
    if (c == "lvstatus") {
        eNkMAIDLVStatus s = eNkMAIDLVStatus_OFF;
        check(sdk("GetLiveViewStatus", [&] { return pLVStatus(s); }), "reading the live view state");
        std::lock_guard<std::mutex> l(g_lvLock);
        return "\"status\":" + std::to_string((int)s) + ",\"frames\":" + std::to_string(g_frameNo) + ",\"sent\":" + std::to_string(g_frameSent) +
               ",\"since_last_ms\":" + std::to_string(g_frameTick ? (long long)(GetTickCount64() - g_frameTick) : -1);
    }
    if (c == "af") return autofocusAt(atol(arg(1).c_str()), atol(arg(2).c_str()), 10000);
    if (c == "focus") {                                 // focus near|far STEPS
        long n = atol(arg(2).c_str());
        if ((arg(1) != "near" && arg(1) != "far") || n < 1) throw Fail{-1, "focus needs near or far, and at least 1 step"};
        return moveFocus(arg(1) == "near", n);
    }
    if (c == "capture") return capture(arg(1), arg(2) == "1", 60000);
    // For testing recovery without waiting for a real failure:
    if (c == "test-crash") { logf("TEST  crash requested"); abort(); }
    if (c == "test-hang") { logf("TEST  hang requested"); Sleep(INFINITE); }
    throw Fail{-1, "unknown command " + c};
}

template <class T> static void load(HMODULE m, T& f, const char* name) {
    f = (T)GetProcAddress(m, name);
    if (!f) { logf("FATAL %s is missing from the SDK", name); packet('J', "{\"event\":\"fatal\",\"error\":" + q(string(name) + " is missing from the SDK") + "}"); quitNow(2); }
}

static void fatal(const string& s) {
    logf("FATAL %s", s.c_str());
    packet('J', "{\"event\":\"fatal\",\"error\":" + q(s) + "}");
    quitNow(2);
}

// ---------------------------------------------------------------- a command without the SDK
static int mtpFail(const char* what, HRESULT hr) {
    printf("{\"ok\":false,\"error\":\"%s\",\"hresult\":\"0x%08lx\"}\n", what, (unsigned long)hr);
    return 1;
}

static int mtpCommand(int argc, wchar_t** argv) {
    HRESULT hr = CoInitializeEx(NULL, COINIT_MULTITHREADED);
    if (FAILED(hr)) return mtpFail("starting COM", hr);
    IPortableDeviceManager* mgr = NULL;
    hr = CoCreateInstance(CLSID_PortableDeviceManager, NULL, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&mgr));
    if (FAILED(hr)) return mtpFail("listing devices", hr);
    DWORD n = 0;
    mgr->GetDevices(NULL, &n);
    vector<PWSTR> ids(n ? n : 1, NULL);
    if (n && FAILED(hr = mgr->GetDevices(ids.data(), &n))) return mtpFail("listing devices", hr);
    PWSTR id = NULL;
    for (DWORD i = 0; i < n && !id; i++) {
        std::wstring low = ids[i];
        for (auto& ch : low) ch = towlower(ch);
        if (low.find(L"vid_04b0") != std::wstring::npos) id = ids[i];           // Nikon's USB vendor number
    }
    if (!id) return mtpFail("no Nikon camera found", 0);

    IPortableDeviceValues* client = NULL;
    IPortableDevice* dev = NULL;
    IPortableDeviceValues* cmd = NULL;
    IPortableDevicePropVariantCollection* params = NULL;
    if (FAILED(hr = CoCreateInstance(CLSID_PortableDeviceValues, NULL, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&client))) ||
        FAILED(hr = CoCreateInstance(CLSID_PortableDeviceFTM, NULL, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&dev))) ||
        FAILED(hr = CoCreateInstance(CLSID_PortableDeviceValues, NULL, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&cmd))) ||
        FAILED(hr = CoCreateInstance(CLSID_PortableDevicePropVariantCollection, NULL, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&params))))
        return mtpFail("preparing the command", hr);
    client->SetStringValue(WPD_CLIENT_NAME, L"nikcam");
    client->SetUnsignedIntegerValue(WPD_CLIENT_MAJOR_VERSION, 1);
    client->SetUnsignedIntegerValue(WPD_CLIENT_MINOR_VERSION, 0);
    client->SetUnsignedIntegerValue(WPD_CLIENT_REVISION, 0);
    if (FAILED(hr = dev->Open(id, client))) return mtpFail("opening the camera", hr);

    ULONG op = wcstoul(argv[2], NULL, 0);
    cmd->SetGuidValue(WPD_PROPERTY_COMMON_COMMAND_CATEGORY, WPD_COMMAND_MTP_EXT_EXECUTE_COMMAND_WITHOUT_DATA_PHASE.fmtid);
    cmd->SetUnsignedIntegerValue(WPD_PROPERTY_COMMON_COMMAND_ID, WPD_COMMAND_MTP_EXT_EXECUTE_COMMAND_WITHOUT_DATA_PHASE.pid);
    cmd->SetUnsignedIntegerValue(WPD_PROPERTY_MTP_EXT_OPERATION_CODE, op);
    for (int i = 3; i < argc; i++) {
        PROPVARIANT v;
        PropVariantInit(&v);
        v.vt = VT_UI4;
        v.ulVal = wcstoul(argv[i], NULL, 0);
        params->Add(&v);
    }
    cmd->SetIPortableDevicePropVariantCollectionValue(WPD_PROPERTY_MTP_EXT_OPERATION_PARAMS, params);
    IPortableDeviceValues* res = NULL;
    if (FAILED(hr = dev->SendCommand(0, cmd, &res))) return mtpFail("sending the command", hr);
    HRESULT done = E_FAIL;
    res->GetErrorValue(WPD_PROPERTY_COMMON_HRESULT, &done);
    if (FAILED(done)) return mtpFail("the driver refused the command", done);
    ULONG code = 0;
    res->GetUnsignedIntegerValue(WPD_PROPERTY_MTP_EXT_RESPONSE_CODE, &code);
    string out = "[";
    IPortableDevicePropVariantCollection* back = NULL;
    if (SUCCEEDED(res->GetIPortableDevicePropVariantCollectionValue(WPD_PROPERTY_MTP_EXT_RESPONSE_PARAMS, &back)) && back) {
        DWORD k = 0;
        back->GetCount(&k);
        for (DWORD i = 0; i < k; i++) {
            PROPVARIANT v;
            PropVariantInit(&v);
            if (SUCCEEDED(back->GetAt(i, &v))) out += (i ? "," : "") + std::to_string(v.ulVal);
        }
    }
    // 0x2001 is "OK"; 0x2019 "busy". The others are in the camera's command document.
    printf("{\"ok\":%s,\"operation\":\"0x%04lx\",\"response\":\"0x%04lx\",\"values\":%s]}\n", code == 0x2001 ? "true" : "false", op, code, out.c_str());
    dev->Close();
    return code == 0x2001 ? 0 : 1;
}

int wmain(int argc, wchar_t** argv) {
    if (argc >= 3 && !wcscmp(argv[1], L"mtp")) return mtpCommand(argc, argv);
    if (argc < 3) { fwprintf(stderr, L"usage: nikcam SDK_BINARY_FOLDER LOG_FILE\n"); return 2; }
    // Keep the real stdout for packets only; anything the SDK prints goes nowhere.
    DuplicateHandle(GetCurrentProcess(), GetStdHandle(STD_OUTPUT_HANDLE), GetCurrentProcess(), &g_out, 0, FALSE, DUPLICATE_SAME_ACCESS);
    FILE* nul;
    freopen_s(&nul, "NUL", "w", stdout);
    SetStdHandle(STD_OUTPUT_HANDLE, (HANDLE)_get_osfhandle(_fileno(stdout)));
    _set_abort_behavior(0, _WRITE_ABORT_MSG);
    // Let Windows save a memory dump if we crash, even if the program that started us had turned that off.
    SetErrorMode(0);
    WerSetFlags(WER_FAULT_REPORTING_NO_UI);
    SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED);

    g_log = CreateFileW(argv[2], FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_ALWAYS, 0, NULL);
    logf("START nikcam pid %lu, built " __DATE__ " " __TIME__, GetCurrentProcessId());

    std::wstring dir = argv[1];
    SetDllDirectoryW(dir.c_str());                      // the SDK loads its other DLLs by name
    HMODULE m = LoadLibraryW((dir + L"\\ControlServiceLayer.dll").c_str());
    if (!m) fatal("could not load the Nikon SDK (Windows error " + std::to_string(GetLastError()) + ") from " + utf8(argv[1]));
    load(m, pInit, "InitializeSDK");
    load(m, pFree, "FreeSDK");
    load(m, pConnect, "ConnectDevice");
    load(m, pDisconnect, "DisconnectDevice");
    load(m, pStartLV, "StartLiveView");
    load(m, pStopLV, "StopLiveView");
    load(m, pLVStatus, "GetLiveViewStatus");
    load(m, pSetLog, "SetLoggingLevel");
    load(m, pShoot, "StartShooting");
    load(m, pGet, "GetCapability");
    load(m, pSet, "SetCapability");
    load(m, pDevices, "EnumDevices");
    load(m, pStart, "StartOperation");
    load(m, pSavePath, "SetImageVideoSavePath");

    sdk("SetLoggingLevel", [&] { return pSetLog(kkNkSDKLogLevel_Error); });
    NkMAIDCSCallback cb = {0};
    cb.pUIReqProc = (LPNKFUNC)onUIRequest;
    cb.pfnEventProc = (LPNKFUNC)onEvent;
    cb.pProgressProc = (LPNKFUNC)onProgress;
    cb.pDataProc = (LPNKFUNC)onData;
    cb.pLiveViewDataProc = (LPNKFUNC)onFrame;
    LPNkMAIDEnumDevices devs = NULL;
    int r = sdk("InitializeSDK", [&] { return pInit(onAlloc, onFree, &cb, &devs, NULL); });
    if (devs) { free(devs->pDeviceData); free(devs); }
    if (r) fatal("the Nikon SDK did not start, error " + std::to_string(r));

    std::thread sender(frameSender);
    packet('J', "{\"event\":\"ready\",\"pid\":" + std::to_string(GetCurrentProcessId()) + "}");

    char line[8192];
    while (fgets(line, sizeof line, stdin)) {
        string s(line);
        while (!s.empty() && (s.back() == '\n' || s.back() == '\r')) s.pop_back();
        vector<string> a(1);
        for (char ch : s) if (ch == '\t') a.emplace_back(); else a.back() += ch;
        if (a.size() < 2) continue;
        logf("CMD   %s", s.c_str());
        string id = "{\"id\":" + q(a[0]);
        if (a[1] == "quit") { packet('J', id + ",\"ok\":true}"); break; }
        try {
            string x = run(a);
            packet('J', id + ",\"ok\":true" + (x.empty() ? "" : "," + x) + "}");
        } catch (const Fail& f) {
            logf("FAIL  %s (%d)", f.text.c_str(), f.code);
            packet('J', id + ",\"ok\":false,\"code\":" + std::to_string(f.code) + ",\"error\":" + q(f.text) + "}");
        }
    }
    if (g_connected) sdk("DisconnectDevice", [&] { return pDisconnect(); });
    sdk("FreeSDK", [&] { return pFree(); });
    { std::lock_guard<std::mutex> l(g_lvLock); g_quit = true; }
    g_lvSig.notify_all();
    sender.join();
    logf("END");
    return 0;
}
