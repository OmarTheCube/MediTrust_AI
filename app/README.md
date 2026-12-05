# MediTrust app (Flutter)

The patient, physician and administrator client for web, Android and iOS. How to run it, and how to point it
at the backend, is in the main [README](../README.md#2-run-the-flutter-app); how the code is organised is in
[ARCHITECTURE.md](../ARCHITECTURE.md#app-modules).

```bash
flutter pub get
flutter run -d chrome      # the backend must be running on http://localhost:8000
flutter analyze            # static checks
flutter test               # widget tests (no backend needed: they use a mock HTTP client)
dart format lib test       # formatting (120 columns, set in analysis_options.yaml)
```
