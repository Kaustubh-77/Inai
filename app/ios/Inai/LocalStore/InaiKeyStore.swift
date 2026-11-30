// Local-store key (A2) for iOS: 32 random bytes kept as a Keychain generic password.
//
// NOT YET COMPILED OR TESTED: this machine has no macOS/Xcode, and the file is not yet added
// to Inai.xcodeproj. It must be built and verified on a Mac (Prompt 7) before it is relied on.
//
// - kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly: never synchronised to iCloud Keychain,
//   never restored onto another device, readable after the first unlock (background sync).
// - The database file is excluded from iCloud/iTunes backup by `excludeFromBackup`.

import Foundation
import Security

@objc(InaiKeyStoreImpl)
public final class InaiKeyStoreImpl: NSObject {
  private static let service = "com.inai.localstore"
  private static let account = "database-key-v1"

  private static func query() -> [String: Any] {
    [
      kSecClass as String: kSecClassGenericPassword,
      kSecAttrService as String: service,
      kSecAttrAccount as String: account,
      kSecAttrSynchronizable as String: kCFBooleanFalse as Any,
    ]
  }

  /// SQLCipher raw-key literal (`x'<64 hex>'`). Creates the key on first use; never replaces
  /// an existing key silently.
  @objc public static func databaseKey() throws -> String {
    var lookup = query()
    lookup[kSecReturnData as String] = true
    lookup[kSecMatchLimit as String] = kSecMatchLimitOne
    var item: CFTypeRef?
    let status = SecItemCopyMatching(lookup as CFDictionary, &item)
    if status == errSecSuccess, let data = item as? Data, data.count == 32 {
      return literal(data)
    }
    if status != errSecItemNotFound {
      throw NSError(domain: "InaiKeyStore", code: Int(status), userInfo: [NSLocalizedDescriptionKey: "key_unavailable"])
    }
    var bytes = Data(count: 32)
    let generated = bytes.withUnsafeMutableBytes { SecRandomCopyBytes(kSecRandomDefault, 32, $0.baseAddress!) }
    guard generated == errSecSuccess else {
      throw NSError(domain: "InaiKeyStore", code: Int(generated), userInfo: [NSLocalizedDescriptionKey: "key_error"])
    }
    var add = query()
    add[kSecValueData as String] = bytes
    add[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
    let added = SecItemAdd(add as CFDictionary, nil)
    guard added == errSecSuccess else {
      throw NSError(domain: "InaiKeyStore", code: Int(added), userInfo: [NSLocalizedDescriptionKey: "key_error"])
    }
    defer { bytes.resetBytes(in: 0..<bytes.count) }
    return literal(bytes)
  }

  @objc public static func hasDatabaseKey() -> Bool {
    SecItemCopyMatching(query() as CFDictionary, nil) == errSecSuccess
  }

  @objc public static func deleteDatabaseKey() throws {
    let status = SecItemDelete(query() as CFDictionary)
    guard status == errSecSuccess || status == errSecItemNotFound else {
      throw NSError(domain: "InaiKeyStore", code: Int(status), userInfo: [NSLocalizedDescriptionKey: "key_error"])
    }
  }

  /// True if the file at `path` starts with the plaintext SQLite header.
  @objc public static func isPlaintextDatabase(atPath path: String) -> Bool {
    guard let handle = FileHandle(forReadingAtPath: path) else { return false }
    defer { try? handle.close() }
    let header = handle.readData(ofLength: 16)
    return header == Data("SQLite format 3\u{0}".utf8)
  }

  /// Deletes the database file and its -wal/-shm/-journal files at path.
  @objc public static func deleteDatabaseFile(atPath path: String) {
    for suffix in ["", "-wal", "-shm", "-journal"] {
      try? FileManager.default.removeItem(atPath: path + suffix)
    }
  }

  @objc public static func excludeFromBackup(path: String) throws {
    var url = URL(fileURLWithPath: path)
    var values = URLResourceValues()
    values.isExcludedFromBackup = true
    try url.setResourceValues(values)
  }

  private static func literal(_ data: Data) -> String {
    "x'" + data.map { String(format: "%02X", $0) }.joined() + "'"
  }
}
