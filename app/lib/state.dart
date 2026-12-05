import 'package:flutter/foundation.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'api.dart';

/// Where the session token is kept between app starts.
abstract class TokenStore {
  Future<String?> read();
  Future<void> write(String? token);
}

/// Keychain (iOS), Keystore-backed storage (Android), encrypted storage (web).
/// Older builds kept the token in plain SharedPreferences: it is moved here once and removed there.
class SecureTokenStore implements TokenStore {
  static const _key = 'token';
  final _secure = const FlutterSecureStorage();

  @override
  Future<String?> read() async {
    final stored = await _secure.read(key: _key);
    if (stored != null) return stored;
    final prefs = await SharedPreferences.getInstance();
    final legacy = prefs.getString(_key);
    if (legacy != null) {
      await _secure.write(key: _key, value: legacy);
      await prefs.remove(_key);
    }
    return legacy;
  }

  @override
  Future<void> write(String? token) async {
    if (token == null) {
      await _secure.delete(key: _key);
    } else {
      await _secure.write(key: _key, value: token);
    }
  }
}

/// In-memory store for tests.
class MemoryTokenStore implements TokenStore {
  String? token;

  @override
  Future<String?> read() async => token;

  @override
  Future<void> write(String? t) async => token = t;
}

/// A saved session (Memento pattern): the token and user of one account, kept so that session can be put
/// back exactly as it was. AppState saves the guardian's own session in one before switching to a dependent.
@immutable
class SessionSnapshot {
  const SessionSnapshot(this.token, this.user);
  final String? token;
  final Map<String, dynamic>? user;
}

/// Session state: the JWT and the signed-in user (a single shared instance, [appState]).
/// Screens observe it (Observer pattern, through ChangeNotifier and ListenableBuilder) and rebuild on change.
class AppState extends ChangeNotifier {
  AppState({TokenStore? store}) : store = store ?? SecureTokenStore() {
    api.onUnauthorized = () {
      // A guardian's session for someone else ended: go back to the guardian's own account.
      if (acting) {
        _restoreGuardian();
      } else {
        _clear();
      }
    };
  }

  TokenStore store;
  Map<String, dynamic>? user;
  bool loading = true;
  String? devCode; // verification code returned by the backend in dev mode

  /// While a guardian acts for a dependent: the guardian's own session, restored by [stopActing].
  /// Never written to the token store, so restarting the app returns to the guardian's own account.
  SessionSnapshot? _guardianSession;

  bool get loggedIn => user != null && api.token != null;
  String get role => (user?['role'] ?? '') as String;
  String get status => (user?['status'] ?? '') as String;
  int get userId => (user?['id'] ?? 0) as int;
  String get name => (user?['full_name'] ?? '') as String;
  String get accountType => (user?['account_type'] ?? 'adult') as String;

  /// True while a guardian is using a dependent's account.
  bool get acting => _guardianSession != null;
  String get guardianName => (_guardianSession?.user?['full_name'] ?? '') as String;

  /// A child books, messages physicians, uploads documents and shares records only through the guardian.
  bool get canAct => !(accountType == 'child' && !acting);

  /// Warnings from an administrator this account has not acknowledged yet.
  List<Map<String, dynamic>> get warnings => user?['warnings'] is List ? asList(user!['warnings']) : const [];

  /// How many people named this account's email as their guardian.
  int get dependents => (user?['dependents'] as num?)?.toInt() ?? 0;

  /// Switch to a dependent's account (the server checks this guardian may act for them).
  Future<void> actFor(int dependentId) async {
    final r = asMap(await api.post('/guardian/dependents/$dependentId/session'));
    _guardianSession ??= SessionSnapshot(api.token, user); // switching between dependents keeps the first save
    api.token = r['token'] as String;
    user = asMap(r['user']);
    notifyListeners();
  }

  /// Back to the guardian's own account. The session on the dependent's account is ended on the server.
  Future<void> stopActing() async {
    if (!acting) return;
    try {
      await api.post('/auth/logout');
    } catch (_) {}
    _restoreGuardian();
  }

  void _restoreGuardian() {
    final saved = _guardianSession;
    _guardianSession = null;
    api.token = saved?.token;
    user = saved?.user;
    notifyListeners();
  }

  Map<String, dynamic>? get physician =>
      user?['physician'] == null ? null : Map<String, dynamic>.from(user!['physician'] as Map);

  bool get physicianApproved => physician?['cert_status'] == 'approved';

  Future<void> restore() async {
    try {
      final t = await store.read();
      if (t != null) {
        api.token = t;
        user = asMap(await api.get('/auth/me'));
      }
    } catch (_) {
      api.token = null;
      user = null;
    }
    loading = false;
    notifyListeners();
  }

  Future<void> _save() => store.write(api.token);

  Future<void> login(String email, String password) async {
    final r = asMap(await api.post('/auth/login', {'email': email.trim(), 'password': password}));
    api.token = r['token'] as String;
    user = asMap(r['user']);
    await _save();
    notifyListeners();
  }

  Future<void> register(Map<String, dynamic> body) async {
    final r = asMap(await api.post('/auth/register', body));
    api.token = r['token'] as String;
    user = asMap(r['user']);
    devCode = r['dev_code'] as String?;
    await _save();
    notifyListeners();
  }

  Future<void> refresh() async {
    user = asMap(await api.get('/auth/me'));
    notifyListeners();
  }

  void setUser(Map<String, dynamic> u) {
    user = u;
    notifyListeners();
  }

  /// After a password change the server ends every older session and returns a new token.
  Future<void> setToken(String token) async {
    api.token = token;
    if (!acting) await _save();
  }

  Future<void> logout() async {
    await stopActing();
    try {
      await api.post('/auth/logout');
    } catch (_) {}
    _clear();
  }

  void _clear() {
    api.token = null;
    user = null;
    devCode = null;
    _guardianSession = null;
    _save();
    notifyListeners();
  }
}

final appState = AppState();
