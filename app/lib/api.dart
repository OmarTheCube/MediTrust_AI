import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:http/http.dart' as http;

import 'config.dart';

class ApiException implements Exception {
  ApiException(this.status, this.message);
  final int status;
  final String message;

  @override
  String toString() => message;
}

/// Thin REST client for the FastAPI backend (Facade pattern): screens call get/post/upload with a path,
/// and this class handles the base URL, the JWT, JSON, timeouts and turning errors into [ApiException]s.
/// The app uses one shared instance, [api] (Singleton).
class ApiClient {
  ApiClient({http.Client? client}) : _client = client ?? http.Client();

  /// Requests give up after this long, so a backend that is down shows an error instead of a spinner.
  static const requestTimeout = Duration(seconds: 30);

  /// Uploads carry up to 15 MB, which takes longer on a mobile connection.
  static const uploadTimeout = Duration(minutes: 3);

  http.Client _client;
  String? token;
  void Function()? onUnauthorized;

  /// Replace the HTTP client (tests use `package:http/testing.dart`'s MockClient).
  set client(http.Client c) => _client = c;

  Uri _uri(String path, [Map<String, String?>? query]) {
    final q = <String, String>{};
    query?.forEach((k, v) {
      if (v != null && v.isNotEmpty) q[k] = v;
    });
    return Uri.parse('$apiBaseUrl$path').replace(queryParameters: q.isEmpty ? null : q);
  }

  Map<String, String> _headers({bool json = true}) {
    final h = <String, String>{};
    if (json) h['Content-Type'] = 'application/json';
    if (token != null) h['Authorization'] = 'Bearer $token';
    return h;
  }

  dynamic _decode(http.Response r) {
    dynamic body;
    if (r.bodyBytes.isNotEmpty) {
      try {
        body = jsonDecode(utf8.decode(r.bodyBytes));
      } catch (_) {
        body = null;
      }
    }
    if (r.statusCode >= 200 && r.statusCode < 300) return body;
    if (r.statusCode == 401 && token != null) onUnauthorized?.call();
    throw ApiException(r.statusCode, _message(body, r.statusCode));
  }

  String _message(dynamic body, int status) {
    if (body is Map && body['detail'] != null) {
      final d = body['detail'];
      if (d is String) return d;
      if (d is List && d.isNotEmpty) {
        return d
            .map((e) {
              if (e is Map) {
                final loc = (e['loc'] is List) ? (e['loc'] as List).last.toString() : '';
                return loc.isEmpty ? '${e['msg']}' : '$loc: ${e['msg']}';
              }
              return e.toString();
            })
            .join('\n');
      }
    }
    return 'Request failed ($status)';
  }

  Future<dynamic> _send(Future<http.Response> Function() call, {Duration timeout = requestTimeout}) async {
    try {
      return _decode(await call().timeout(timeout));
    } on ApiException {
      rethrow;
    } on TimeoutException {
      throw ApiException(0, 'The server at $apiBaseUrl did not answer in time. Try again.');
    } catch (e) {
      throw ApiException(0, 'Cannot reach the server at $apiBaseUrl. Is the backend running?');
    }
  }

  Future<dynamic> get(String path, [Map<String, String?>? query]) =>
      _send(() => _client.get(_uri(path, query), headers: _headers()));

  Future<dynamic> post(String path, [Object? body, Duration timeout = requestTimeout]) => _send(
    () => _client.post(_uri(path), headers: _headers(), body: jsonEncode(body ?? <String, dynamic>{})),
    timeout: timeout,
  );

  Future<dynamic> put(String path, Object body) =>
      _send(() => _client.put(_uri(path), headers: _headers(), body: jsonEncode(body)));

  Future<dynamic> patch(String path, Object body) =>
      _send(() => _client.patch(_uri(path), headers: _headers(), body: jsonEncode(body)));

  Future<dynamic> delete(String path) => _send(() => _client.delete(_uri(path), headers: _headers()));

  /// Multipart upload of one file plus optional text fields.
  Future<dynamic> upload(String path, Uint8List bytes, String filename, {Map<String, String>? fields}) {
    return _send(() async {
      final req = http.MultipartRequest('POST', _uri(path));
      req.headers.addAll(_headers(json: false));
      if (fields != null) req.fields.addAll(fields);
      req.files.add(http.MultipartFile.fromBytes('file', bytes, filename: filename));
      final streamed = await _client.send(req);
      return http.Response.fromStream(streamed);
    }, timeout: uploadTimeout);
  }

  /// Raw bytes (used for authenticated image previews).
  Future<Uint8List> bytes(String path) async {
    http.Response r;
    try {
      r = await _client.get(_uri(path), headers: _headers(json: false)).timeout(requestTimeout);
    } catch (_) {
      throw ApiException(0, 'Cannot reach the server');
    }
    if (r.statusCode != 200) {
      throw ApiException(r.statusCode, 'Preview not available (${r.statusCode})');
    }
    return r.bodyBytes;
  }
}

final api = ApiClient();

Map<String, dynamic> asMap(dynamic v) => Map<String, dynamic>.from(v as Map);

List<Map<String, dynamic>> asList(dynamic v) => (v as List).map((e) => Map<String, dynamic>.from(e as Map)).toList();
