/*
 * Disposable Windows CI fixture only. This program copies and launches itself,
 * never a supplied executable. No elevation, external address, provider,
 * firewall change, credential input, or AppContainer capability is supported.
 * Cite Microsoft APIs and run only after independent review (see README.md).
 */
#define _WIN32_WINNT 0x0602
#define WIN32_LEAN_AND_MEAN
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <aclapi.h>
#include <bcrypt.h>
#include <objbase.h>
#include <sddl.h>
#include <stdio.h>
#include <string.h>
#include <userenv.h>
#include <wchar.h>

#pragma comment(lib, "ws2_32.lib")
#pragma comment(lib, "advapi32.lib")
#pragma comment(lib, "bcrypt.lib")
#pragma comment(lib, "ole32.lib")
#pragma comment(lib, "userenv.lib")

enum { SID_CHARS = 184, WAIT_MS = 15000, TEST_PORT_COUNT = 2 };
static const DWORD CHALLENGE = 0x41455843UL, RECEIPT = 0x41455852UL;

typedef struct {
    DWORD header;
    USHORT ports[TEST_PORT_COUNT];
    BYTE unique[16];
    WCHAR sid[SID_CHARS];
} Challenge;

typedef struct {
    DWORD header, role, ipv4, ipv6;
    BYTE unique[16];
} Receipt;

static BOOL in_disposable_runner(void)
{
    WCHAR value[40];
    return GetEnvironmentVariableW(L"GITHUB_ACTIONS", value, _countof(value)) == 4
        && wcscmp(value, L"true") == 0
        && GetEnvironmentVariableW(L"RUNNER_ENVIRONMENT", value, _countof(value)) == 13
        && wcscmp(value, L"github-hosted") == 0
        && GetEnvironmentVariableW(L"RUNNER_OS", value, _countof(value)) == 7
        && wcscmp(value, L"Windows") == 0;
}

static void close_handle(HANDLE *handle)
{
    if (*handle && *handle != INVALID_HANDLE_VALUE)
        CloseHandle(*handle);
    *handle = NULL;
}

static BOOL is_parent_user_scope(LPCWSTR path, BOOL directory)
{
    DWORD flags = GetFileAttributesW(path);
    return flags != INVALID_FILE_ATTRIBUTES && !(flags & FILE_ATTRIBUTE_REPARSE_POINT)
        && ((flags & FILE_ATTRIBUTE_DIRECTORY) != 0) == (directory != FALSE);
}

static BOOL own_executable(WCHAR file[MAX_PATH])
{
    DWORD n = GetModuleFileNameW(NULL, file, MAX_PATH);
    return n > 0 && n < MAX_PATH && is_parent_user_scope(file, FALSE);
}

static BOOL transfer(HANDLE pipe, void *data, DWORD size, BOOL write)
{
    BYTE *bytes = (BYTE *)data;
    while (size) {
        DWORD n = 0;
        BOOL ok = write ? WriteFile(pipe, bytes, size, &n, NULL)
                        : ReadFile(pipe, bytes, size, &n, NULL);
        if (!ok || n == 0)
            return FALSE;
        bytes += n;
        size -= n;
    }
    return TRUE;
}

static int local_address(SOCKADDR_STORAGE *address, int family, USHORT port)
{
    ZeroMemory(address, sizeof(*address));
    if (family == AF_INET) {
        SOCKADDR_IN *a = (SOCKADDR_IN *)address;
        a->sin_family = AF_INET;
        a->sin_port = htons(port);
        a->sin_addr.s_addr = htonl(INADDR_LOOPBACK);
        return (int)sizeof(*a);
    }
    if (family == AF_INET6) {
        SOCKADDR_IN6 *a = (SOCKADDR_IN6 *)address;
        a->sin6_family = AF_INET6;
        a->sin6_port = htons(port);
        a->sin6_addr.u.Byte[15] = 1;
        return (int)sizeof(*a);
    }
    return 0;
}

/* This helper can only attempt one generated literal loopback address at once.
 * WSAEACCES anywhere in the loopback probe path is a blocked path, not proof
 * that a TCP packet was sent or that connect itself was reached.
 */
static DWORD connect_loopback(int family, USHORT port)
{
    SOCKADDR_STORAGE addr;
    int len = local_address(&addr, family, port);
    if (len == 0 || port == 0)
        return WSAEINVAL;
    SOCKET s = WSASocketW(family, SOCK_STREAM, IPPROTO_TCP, NULL, 0, WSA_FLAG_NO_HANDLE_INHERIT);
    if (s == INVALID_SOCKET)
        return (DWORD)WSAGetLastError();
    DWORD error = 0;
    u_long nonblocking = 1;
    if (ioctlsocket(s, FIONBIO, &nonblocking) == SOCKET_ERROR) {
        error = (DWORD)WSAGetLastError();
    } else if (connect(s, (SOCKADDR *)&addr, len) == SOCKET_ERROR) {
        error = (DWORD)WSAGetLastError();
        if (error == WSAEWOULDBLOCK) {
            fd_set ready, failed;
            struct timeval limit = {2, 0};
            FD_ZERO(&ready);
            FD_ZERO(&failed);
            FD_SET(s, &ready);
            FD_SET(s, &failed);
            int rc = select(0, NULL, &ready, &failed, &limit);
            if (rc <= 0) {
                error = rc == 0 ? WSAETIMEDOUT : (DWORD)WSAGetLastError();
            } else {
                int socket_error = 0;
                int size = (int)sizeof(socket_error);
                rc = getsockopt(s, SOL_SOCKET, SO_ERROR, (char *)&socket_error, &size);
                error = rc == 0 ? (DWORD)socket_error : (DWORD)WSAGetLastError();
                if (!error && FD_ISSET(s, &failed))
                    error = WSAEINVAL;
            }
        }
    }
    closesocket(s);
    return error;
}

static BOOL live_control(int family, SOCKET *listener, USHORT *port)
{
    SOCKADDR_STORAGE address;
    int len = local_address(&address, family, 0);
    SOCKET fd = WSASocketW(family, SOCK_STREAM, IPPROTO_TCP, NULL, 0, WSA_FLAG_NO_HANDLE_INHERIT);
    SOCKET accepted = INVALID_SOCKET;
    if (fd == INVALID_SOCKET)
        return FALSE;
    if (family == AF_INET6) {
        const DWORD only_v6 = 1;
        if (setsockopt(fd, IPPROTO_IPV6, IPV6_V6ONLY, (const char *)&only_v6,
                       (int)sizeof(only_v6)) != 0)
            goto fail;
    }
    if (!len || bind(fd, (SOCKADDR *)&address, len) || listen(fd, 4)
            || getsockname(fd, (SOCKADDR *)&address, &len))
        goto fail;
    *port = ntohs(family == AF_INET ? ((SOCKADDR_IN *)&address)->sin_port
                                   : ((SOCKADDR_IN6 *)&address)->sin6_port);
    if (!*port || connect_loopback(family, *port) != 0)
        goto fail;
    fd_set ready;
    struct timeval limit = {2, 0};
    FD_ZERO(&ready);
    FD_SET(fd, &ready);
    if (select(0, &ready, NULL, NULL, &limit) != 1)
        goto fail;
    accepted = accept(fd, NULL, NULL);
    if (accepted == INVALID_SOCKET)
        goto fail;
    closesocket(accepted);
    *listener = fd;
    return TRUE;
fail:
    closesocket(fd);
    return FALSE;
}

static BOOL token_is_probe_container(const WCHAR *expected)
{
    HANDLE token = NULL;
    PSID sid = NULL;
    TOKEN_APPCONTAINER_INFORMATION *box = NULL;
    DWORD flag = 0, size = 0;
    TOKEN_GROUPS capabilities;
    BOOL ok = FALSE;
    if (!ConvertStringSidToSidW(expected, &sid)
            || !OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &token)
            || !GetTokenInformation(token, TokenIsAppContainer, &flag, (DWORD)sizeof(flag), &size)
            || flag != 1)
        goto done;
    if (!GetTokenInformation(token, TokenCapabilities, &capabilities, (DWORD)sizeof(capabilities), &size)
            || capabilities.GroupCount != 0)
        goto done;
    GetTokenInformation(token, TokenAppContainerSid, NULL, 0, &size);
    if (size < sizeof(*box) || size > 1024)
        goto done;
    box = (TOKEN_APPCONTAINER_INFORMATION *)LocalAlloc(LPTR, size);
    if (!box || !GetTokenInformation(token, TokenAppContainerSid, box, size, &size)
            || !box->TokenAppContainer || !EqualSid(box->TokenAppContainer, sid))
        goto done;
    ok = TRUE;
done:
    if (box)
        LocalFree(box);
    if (sid)
        LocalFree(sid);
    close_handle(&token);
    return ok;
}

/* Generic Win32 API usage, but only our two fixed fixture roles can be run. */
static BOOL start_fixture(const WCHAR *file, const WCHAR *working,
                          const WCHAR *environment, BOOL first, PSID sid,
                          const HANDLE inherited[2], PROCESS_INFORMATION *process)
{
    STARTUPINFOEXW setup;
    SECURITY_CAPABILITIES caps;
    WCHAR command[MAX_PATH + 40];
    SIZE_T bytes = 0;
    BOOL initialized = FALSE, ok = FALSE;
    ZeroMemory(&setup, sizeof(setup));
    ZeroMemory(&caps, sizeof(caps));
    ZeroMemory(process, sizeof(*process));
    setup.StartupInfo.cb = (DWORD)sizeof(setup);
    setup.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
    setup.StartupInfo.hStdInput = inherited[0];
    setup.StartupInfo.hStdOutput = inherited[1];
    setup.StartupInfo.hStdError = inherited[1];
    caps.AppContainerSid = sid; /* Capabilities = NULL; CapabilityCount = 0. */
    if (swprintf_s(command, _countof(command), L"\"%ls\" %ls", file,
                   first ? L"--fixture-child" : L"--fixture-descendant") < 0)
        return FALSE;
    InitializeProcThreadAttributeList(NULL, first ? 2 : 1, 0, &bytes);
    setup.lpAttributeList = (LPPROC_THREAD_ATTRIBUTE_LIST)LocalAlloc(LPTR, bytes);
    if (!setup.lpAttributeList)
        return FALSE;
    initialized = InitializeProcThreadAttributeList(setup.lpAttributeList, first ? 2 : 1, 0, &bytes);
    if (!initialized || !UpdateProcThreadAttribute(setup.lpAttributeList, 0,
            PROC_THREAD_ATTRIBUTE_HANDLE_LIST, (PVOID)inherited, sizeof(HANDLE) * 2, NULL, NULL))
        goto done;
    if (first && !UpdateProcThreadAttribute(setup.lpAttributeList, 0,
            PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES, &caps, sizeof(caps), NULL, NULL))
        goto done;
    ok = CreateProcessW(file, command, NULL, NULL, TRUE,
        CREATE_UNICODE_ENVIRONMENT | EXTENDED_STARTUPINFO_PRESENT | (first ? CREATE_SUSPENDED : 0),
        (PVOID)environment, working, &setup.StartupInfo, process);
done:
    if (initialized)
        DeleteProcThreadAttributeList(setup.lpAttributeList);
    LocalFree(setup.lpAttributeList);
    return ok;
}

static int child(BOOL first)
{
    const HANDLE handles[2] = {GetStdHandle(STD_INPUT_HANDLE), GetStdHandle(STD_OUTPUT_HANDLE)};
    Challenge input;
    Receipt output;
    WSADATA ws;
    ZeroMemory(&input, sizeof(input));
    ZeroMemory(&output, sizeof(output));
    if (GetFileType(handles[0]) != FILE_TYPE_PIPE || GetFileType(handles[1]) != FILE_TYPE_PIPE
            || !transfer(handles[0], &input, (DWORD)sizeof(input), FALSE)
            || input.header != CHALLENGE || input.sid[SID_CHARS - 1] != 0
            || !token_is_probe_container(input.sid))
        return 10;
    if (WSAStartup(MAKEWORD(2, 2), &ws))
        return 11;
    output.header = RECEIPT;
    output.role = first ? 1UL : 2UL;
    memcpy(output.unique, input.unique, sizeof(output.unique));
    output.ipv4 = connect_loopback(AF_INET, input.ports[0]);
    output.ipv6 = connect_loopback(AF_INET6, input.ports[1]);
    WSACleanup();
    if (!transfer(handles[1], &output, (DWORD)sizeof(output), TRUE))
        return 12;
    if (output.ipv4 != WSAEACCES || output.ipv6 != WSAEACCES)
        return 13;
    if (first) {
        WCHAR file[MAX_PATH];
        PROCESS_INFORMATION second;
        DWORD code = STILL_ACTIVE;
        if (!own_executable(file)
                || !SetHandleInformation(handles[0], HANDLE_FLAG_INHERIT, HANDLE_FLAG_INHERIT)
                || !SetHandleInformation(handles[1], HANDLE_FLAG_INHERIT, HANDLE_FLAG_INHERIT)
                || !start_fixture(file, NULL, NULL, FALSE, NULL, handles, &second))
            return 14;
        close_handle(&second.hThread);
        if (WaitForSingleObject(second.hProcess, WAIT_MS) != WAIT_OBJECT_0
                || !GetExitCodeProcess(second.hProcess, &code))
            code = STILL_ACTIVE;
        close_handle(&second.hProcess); /* Outer kill-on-close job owns the lifetime. */
        if (code != 0)
            return 15;
    }
    return 0;
}

static BOOL grant_scope_read_execute(WCHAR *path, PSID sid)
{
    PSECURITY_DESCRIPTOR desc = NULL;
    PACL old_acl = NULL, new_acl = NULL;
    EXPLICIT_ACCESS_W access;
    BOOL ok = FALSE;
    ZeroMemory(&access, sizeof(access));
    access.grfAccessPermissions = FILE_GENERIC_READ | FILE_GENERIC_EXECUTE;
    access.grfAccessMode = GRANT_ACCESS;
    access.grfInheritance = NO_INHERITANCE;
    BuildTrusteeWithSidW(&access.Trustee, sid);
    if (GetNamedSecurityInfoW(path, SE_FILE_OBJECT, DACL_SECURITY_INFORMATION,
            NULL, NULL, &old_acl, NULL, &desc) != ERROR_SUCCESS || !old_acl)
        goto done;
    if (SetEntriesInAclW(1, &access, old_acl, &new_acl) != ERROR_SUCCESS)
        goto done;
    ok = SetNamedSecurityInfoW(path, SE_FILE_OBJECT, DACL_SECURITY_INFORMATION,
                              NULL, NULL, new_acl, NULL) == ERROR_SUCCESS;
done:
    if (new_acl)
        LocalFree(new_acl);
    if (desc)
        LocalFree(desc);
    return ok;
}

static BOOL finish_job(HANDLE job, BOOL *forced)
{
    JOBOBJECT_BASIC_ACCOUNTING_INFORMATION state;
    if (!QueryInformationJobObject(job, JobObjectBasicAccountingInformation,
                                   &state, (DWORD)sizeof(state), NULL))
        return FALSE;
    if (!state.ActiveProcesses)
        return TRUE;
    *forced = TRUE;
    /* This is our unnamed fixture-only job, never a caller-supplied job. */
    if (!TerminateJobObject(job, 2))
        return FALSE;
    ULONGLONG deadline = GetTickCount64() + 3000;
    do {
        if (!QueryInformationJobObject(job, JobObjectBasicAccountingInformation,
                                       &state, (DWORD)sizeof(state), NULL))
            return FALSE;
        if (!state.ActiveProcesses)
            return TRUE;
        Sleep(10);
    } while (GetTickCount64() < deadline);
    return FALSE;
}

static int parent(void)
{
    Challenge input;
    Receipt one, two;
    PSID sid = NULL;
    LPWSTR sid_text = NULL, folder = NULL;
    WCHAR name[64] = L"AgentExtensions.Preflight.";
    WCHAR original[MAX_PATH], copy[MAX_PATH], windows[MAX_PATH], environment[MAX_PATH + 24];
    SOCKET listeners[TEST_PORT_COUNT] = {INVALID_SOCKET, INVALID_SOCKET};
    HANDLE job = NULL, in_read = NULL, in_write = NULL, out_read = NULL, out_write = NULL;
    PROCESS_INFORMATION process;
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits;
    SECURITY_ATTRIBUTES pipes = {(DWORD)sizeof(pipes), NULL, TRUE};
    WSADATA ws;
    BOOL created = FALSE, network = FALSE, assigned = FALSE, clean = TRUE;
    const char *stage = "random";
    int result = 2;
    DWORD child_exit = STILL_ACTIVE;
    copy[0] = 0;

    ZeroMemory(&input, sizeof(input));
    ZeroMemory(&process, sizeof(process));
    ZeroMemory(&limits, (DWORD)sizeof(limits));
    if (BCryptGenRandom(NULL, input.unique, (ULONG)sizeof(input.unique),
                        BCRYPT_USE_SYSTEM_PREFERRED_RNG) != 0)
        goto done;
    for (size_t i = 0; i < sizeof(input.unique); ++i) {
        size_t len = wcslen(name);
        if (swprintf_s(name + len, _countof(name) - len, L"%02x", (unsigned)input.unique[i]) != 2)
            goto done;
    }

    stage = "parent-loopback-controls";
    if (WSAStartup(MAKEWORD(2, 2), &ws))
        goto done;
    network = TRUE;
    if (!live_control(AF_INET, &listeners[0], &input.ports[0])
            || !live_control(AF_INET6, &listeners[1], &input.ports[1]))
        goto done;

    stage = "unique-appcontainer";
    /* Never reuse or delete an already existing profile. S_OK means ours. */
    if (CreateAppContainerProfile(name, name, L"Disposable Agent Extensions CI fixture",
                                  NULL, 0, &sid) != S_OK)
        goto done;
    created = TRUE;
    if (!sid || !ConvertSidToStringSidW(sid, &sid_text) || wcslen(sid_text) >= SID_CHARS
            || GetAppContainerFolderPath(sid_text, &folder) != S_OK
            || !folder || !is_parent_user_scope(folder, TRUE))
        goto done;
    input.header = CHALLENGE;
    memcpy(input.sid, sid_text, (wcslen(sid_text) + 1) * sizeof(WCHAR));

    stage = "stage-self-only";
    if (!own_executable(original)
            || swprintf_s(copy, _countof(copy), L"%ls\\ae-isolation-fixture.exe", folder) < 0
            || !CopyFileW(original, copy, TRUE) || !is_parent_user_scope(copy, FALSE)
            || !grant_scope_read_execute(copy, sid))
        goto done;
    UINT n = GetSystemWindowsDirectoryW(windows, MAX_PATH);
    if (!n || n >= MAX_PATH)
        goto done;
    int used = swprintf_s(environment, _countof(environment), L"SystemRoot=%ls", windows);
    if (used < 0 || (size_t)used + 1 >= _countof(environment))
        goto done;
    environment[used + 1] = 0; /* Double-NUL Unicode environment. No inherited credentials. */

    stage = "stdio-and-job";
    job = CreateJobObjectW(NULL, NULL);
    limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                                             | JOB_OBJECT_LIMIT_ACTIVE_PROCESS;
    limits.BasicLimitInformation.ActiveProcessLimit = 2;
    if (!job || !SetInformationJobObject(job, JobObjectExtendedLimitInformation,
                                         &limits, (DWORD)sizeof(limits))
            || !CreatePipe(&in_read, &in_write, &pipes, 4096)
            || !CreatePipe(&out_read, &out_write, &pipes, 4096)
            || !SetHandleInformation(in_write, HANDLE_FLAG_INHERIT, 0)
            || !SetHandleInformation(out_read, HANDLE_FLAG_INHERIT, 0))
        goto done;
    const HANDLE inherited[2] = {in_read, out_write};

    stage = "sandbox-launch";
    if (!start_fixture(copy, folder, environment, TRUE, sid, inherited, &process))
        goto done;
    assigned = AssignProcessToJobObject(job, process.hProcess);
    if (!assigned)
        goto done;
    if (ResumeThread(process.hThread) == (DWORD)-1)
        goto done;
    close_handle(&process.hThread);
    close_handle(&in_read);
    /* Keep our own write handle open until PeekNamedPipe checks the buffered
       reports. This avoids relying on peek behavior on a disconnected pipe. */

    stage = "stdio-roundtrip";
    /* Exactly two small messages fit the private pipe buffer. */
    if (!transfer(in_write, &input, (DWORD)sizeof(input), TRUE)
            || !transfer(in_write, &input, (DWORD)sizeof(input), TRUE))
        goto done;
    close_handle(&in_write);
    if (WaitForSingleObject(process.hProcess, WAIT_MS) != WAIT_OBJECT_0)
        goto done;
    if (!GetExitCodeProcess(process.hProcess, &child_exit) || child_exit != 0)
        goto done;
    stage = "read-receipts";
    DWORD bytes = 0;
    /* Avoid waiting on a read if the expected full protocol isn't buffered. */
    if (!PeekNamedPipe(out_read, NULL, 0, NULL, &bytes, NULL)
            || bytes != (DWORD)(sizeof(one) + sizeof(two))
            || !transfer(out_read, &one, (DWORD)sizeof(one), FALSE)
            || !transfer(out_read, &two, (DWORD)sizeof(two), FALSE))
        goto done;
    stage = "verify-receipts";
    if (one.header != RECEIPT || two.header != RECEIPT || one.role != 1 || two.role != 2
            || memcmp(one.unique, input.unique, sizeof(input.unique)) != 0
            || memcmp(two.unique, input.unique, sizeof(input.unique)) != 0
            || one.ipv4 != WSAEACCES || one.ipv6 != WSAEACCES
            || two.ipv4 != WSAEACCES || two.ipv6 != WSAEACCES)
        goto done;
    result = 0;
done:
    if (process.hProcess && !assigned && !TerminateProcess(process.hProcess, 2))
        clean = FALSE; /* Only a child this program created, still suspended. */
    if (job) {
        BOOL forced = FALSE;
        if (!finish_job(job, &forced))
            clean = FALSE;
        if (result == 0 && forced) {
            stage = "unexpected-active-job";
            result = 2; /* Even verified cleanup cannot count this as a pass. */
        }
    }
    close_handle(&job); /* Also guarantees a final kill-on-close request. */
    if (process.hProcess && WaitForSingleObject(process.hProcess, 3000) != WAIT_OBJECT_0)
        clean = FALSE;
    close_handle(&process.hProcess);
    close_handle(&process.hThread);
    close_handle(&in_read);
    close_handle(&in_write);
    close_handle(&out_read);
    close_handle(&out_write);
    for (int i = 0; i < TEST_PORT_COUNT; ++i)
        if (listeners[i] != INVALID_SOCKET)
            closesocket(listeners[i]);
    if (network)
        WSACleanup();
    if (folder)
        CoTaskMemFree(folder);
    if (sid_text)
        LocalFree(sid_text);
    if (sid)
        FreeSid(sid);
    if (created && DeleteAppContainerProfile(name) != S_OK)
        clean = FALSE;
    if (copy[0]) {
        if (GetFileAttributesW(copy) != INVALID_FILE_ATTRIBUTES) {
            clean = FALSE;
        } else {
            DWORD error = GetLastError();
            if (error != ERROR_FILE_NOT_FOUND && error != ERROR_PATH_NOT_FOUND)
                clean = FALSE;
        }
    }
    if (result || !clean) {
        printf("{\"status\":\"blocked\",\"stage\":\"%s\","
               "\"fixture_exit\":%lu,\"cleanup\":%s}\n",
               stage, child_exit, clean ? "true" : "false");
        return 2;
    }
    puts("{\"status\":\"passed\",\"fixture_only\":true,\"positive_loopback_controls\":2,"
         "\"isolated_stdio_receipts\":2,\"zero_capabilities\":true,"
         "\"loopback_probe_denied\":[\"ipv4\",\"ipv6\"],\"remote_probe\":false,\"cleanup\":true}");
    return 0;
}

int wmain(int argc, WCHAR **argv)
{
    if (argc == 2 && wcscmp(argv[1], L"--fixture-child") == 0)
        return child(TRUE);
    if (argc == 2 && wcscmp(argv[1], L"--fixture-descendant") == 0)
        return child(FALSE);
    if (argc != 2 || wcscmp(argv[1], L"--disposable-github-runner") != 0
            || !in_disposable_runner()) {
        puts("{\"status\":\"blocked\",\"stage\":\"disposable-runner-required\"}");
        return 2;
    }
    return parent();
}
