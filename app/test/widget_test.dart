import 'package:flutter_test/flutter_test.dart';
import 'package:meditrust_app/util.dart';

void main() {
  test('date helpers', () {
    expect(isoDate(DateTime(2026, 1, 5)), '2026-01-05');
    expect(fmtTime(DateTime(2026, 1, 5, 9, 3)), '09:03');
    expect(pct(0.956), '95.6%');
  });
}
