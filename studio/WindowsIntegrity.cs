using System;
using System.ComponentModel;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Principal;

// Inspect labels only. Never change a folder ACL or request elevation.
static class WindowsIntegrity
{
    const int Medium = 0x2000;
    const int TokenIntegrityLevel = 25;
    const int LabelSecurityInformation = 0x10;
    const int MandatoryLabelAce = 0x11;
    [DllImport("advapi32.dll", SetLastError = true)]
    static extern bool GetTokenInformation(IntPtr token, int type, IntPtr data, int length, out int size);
    [DllImport("advapi32.dll", CharSet = CharSet.Unicode)]
    static extern int GetNamedSecurityInfo(string path, int kind, int fields, IntPtr owner, IntPtr group,
        IntPtr dacl, out IntPtr sacl, out IntPtr descriptor);
    [DllImport("advapi32.dll", SetLastError = true)]
    static extern bool GetAce(IntPtr acl, int index, out IntPtr ace);
    [DllImport("kernel32.dll")]
    static extern IntPtr LocalFree(IntPtr memory);

    public static bool IsLow()
    {
        using (var user = WindowsIdentity.GetCurrent())
        {
            int size;
            var data = Marshal.AllocHGlobal(256);
            try
            {
                if (!GetTokenInformation(user.Token, TokenIntegrityLevel, data, 256, out size))
                    throw new Win32Exception(Marshal.GetLastWin32Error());
                return LowSid(Marshal.ReadIntPtr(data));
            }
            finally { Marshal.FreeHGlobal(data); }
        }
    }

    static bool LowSid(IntPtr pointer)
    {
        var sid = new SecurityIdentifier(pointer).Value;
        int value;
        if (!sid.StartsWith("S-1-16-", StringComparison.Ordinal) || !int.TryParse(sid.Substring(7), out value))
            throw new IOException("无法确认 Windows 权限级别。");
        return value < Medium;
    }

    public static void CheckFile(string path)
    {
        IntPtr acl, descriptor;
        int error = GetNamedSecurityInfo(path, 1, LabelSecurityInformation, IntPtr.Zero,
            IntPtr.Zero, IntPtr.Zero, out acl, out descriptor);
        if (error != 0) throw new IOException("无法检查安装位置的权限。" + new Win32Exception(error).Message);
        try
        {
            if (acl == IntPtr.Zero) return;
            int count = (ushort)Marshal.ReadInt16(acl, 4);
            for (int i = 0; i < count; i++)
            {
                IntPtr ace;
                if (!GetAce(acl, i, out ace)) throw new Win32Exception(Marshal.GetLastWin32Error());
                // SYSTEM_MANDATORY_LABEL_ACE contains an ACE_HEADER and access mask before the SID.
                if (Marshal.ReadByte(ace) == MandatoryLabelAce && LowSid(IntPtr.Add(ace, 8)))
                    throw new IOException("该目录会限制应用导出文件，请改用默认位置或其他普通文件夹。");
            }
        }
        finally { if (descriptor != IntPtr.Zero) LocalFree(descriptor); }
    }
}
