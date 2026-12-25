import ctypes
from ctypes import wintypes

FILE_READ_ATTRIBUTES = 0x0080
FILE_LIST_DIRECTORY = 0x0001
GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
SYNCHRONIZE = 0x00100000
DELETE = 0x00010000
FILE_SHARE_READ = 0x00000001
OPEN_EXISTING = 3
FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
FILE_ATTRIBUTE_TAG_INFO_CLASS = 9
FILE_STANDARD_INFO_CLASS = 1
FILE_DISPOSITION_INFO_CLASS = 4
FILE_DISPOSITION_INFO_EX_CLASS = 21
FILE_DISPOSITION_DELETE = 0x00000001
FILE_DISPOSITION_IGNORE_READONLY_ATTRIBUTE = 0x00000010
FILE_RENAME_INFORMATION = 10
FILE_FULL_DIRECTORY_INFO_CLASS = 14
FILE_FULL_DIRECTORY_RESTART_INFO_CLASS = 15
FILE_OPEN = 1
FILE_CREATE = 2
FILE_OPEN_IF = 3
FILE_DIRECTORY_FILE = 0x00000001
FILE_SYNCHRONOUS_IO_NONALERT = 0x00000020
FILE_OPEN_REPARSE_POINT = 0x00200000
OBJ_CASE_INSENSITIVE = 0x00000040
ERROR_NO_MORE_FILES = 18
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
IO_REPARSE_TAG_AF_UNIX = 0x80000023
IO_REPARSE_TAG_SYMLINK = 0xA000000C

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_create_file = _kernel32.CreateFileW
_create_file.argtypes = (
    wintypes.LPCWSTR,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.LPVOID,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.HANDLE,
)
_create_file.restype = wintypes.HANDLE
_close_handle = _kernel32.CloseHandle
_close_handle.argtypes = (wintypes.HANDLE,)
_close_handle.restype = wintypes.BOOL
_get_info = _kernel32.GetFileInformationByHandleEx
_get_info.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
_get_info.restype = wintypes.BOOL
_set_info = _kernel32.SetFileInformationByHandle
_set_info.argtypes = _get_info.argtypes
_set_info.restype = wintypes.BOOL
_read_file = _kernel32.ReadFile
_read_file.argtypes = (
    wintypes.HANDLE,
    wintypes.LPVOID,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    wintypes.LPVOID,
)
_read_file.restype = wintypes.BOOL
_write_file = _kernel32.WriteFile
_write_file.argtypes = _read_file.argtypes
_write_file.restype = wintypes.BOOL
_ntdll = ctypes.WinDLL("ntdll")
_rename_file = _ntdll.NtSetInformationFile
_rename_file.argtypes = (
    wintypes.HANDLE,
    wintypes.LPVOID,
    wintypes.LPVOID,
    wintypes.ULONG,
    ctypes.c_int,
)
_rename_file.restype = ctypes.c_long
_status_to_error = _ntdll.RtlNtStatusToDosError
_status_to_error.argtypes = (ctypes.c_long,)
_status_to_error.restype = wintypes.ULONG
_create_relative = _ntdll.NtCreateFile
_create_relative.argtypes = (
    ctypes.POINTER(wintypes.HANDLE),
    wintypes.DWORD,
    wintypes.LPVOID,
    wintypes.LPVOID,
    wintypes.LPVOID,
    wintypes.ULONG,
    wintypes.ULONG,
    wintypes.ULONG,
    wintypes.ULONG,
    wintypes.LPVOID,
    wintypes.ULONG,
)
_create_relative.restype = ctypes.c_long


class FileAttributeTagInfo(ctypes.Structure):
    _fields_ = [("attributes", wintypes.DWORD), ("tag", wintypes.DWORD)]


class FileStandardInfo(ctypes.Structure):
    _fields_ = [
        ("allocation_size", ctypes.c_longlong),
        ("end_of_file", ctypes.c_longlong),
        ("number_of_links", wintypes.DWORD),
        ("delete_pending", ctypes.c_ubyte),
        ("directory", ctypes.c_ubyte),
    ]


class FileRenameInfo(ctypes.Structure):
    _fields_ = [
        ("replace", wintypes.BOOL),
        ("root", wintypes.HANDLE),
        ("length", wintypes.DWORD),
        ("name", wintypes.WCHAR * 1),
    ]


class IoStatusBlock(ctypes.Structure):
    _fields_ = [("status", ctypes.c_void_p), ("information", ctypes.c_size_t)]


class UnicodeString(ctypes.Structure):
    _fields_ = [
        ("length", wintypes.USHORT),
        ("maximum_length", wintypes.USHORT),
        ("buffer", wintypes.LPWSTR),
    ]


class ObjectAttributes(ctypes.Structure):
    _fields_ = [
        ("length", wintypes.ULONG),
        ("root", wintypes.HANDLE),
        ("name", ctypes.POINTER(UnicodeString)),
        ("attributes", wintypes.ULONG),
        ("security_descriptor", wintypes.LPVOID),
        ("security_qos", wintypes.LPVOID),
    ]
