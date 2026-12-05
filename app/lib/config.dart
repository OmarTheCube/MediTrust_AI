import 'package:flutter/foundation.dart';

/// Backend address. Override at run time with:
///   flutter run --dart-define=API_URL=http://192.168.1.20:8000
const String _fromEnv = String.fromEnvironment('API_URL');

String get apiBaseUrl {
  if (_fromEnv.isNotEmpty) return _fromEnv;
  // The Android emulator reaches the host machine at 10.0.2.2.
  if (!kIsWeb && defaultTargetPlatform == TargetPlatform.android) {
    return 'http://10.0.2.2:8000';
  }
  return 'http://localhost:8000';
}
