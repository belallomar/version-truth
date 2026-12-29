import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:stale_flutter_app/main.dart';
import 'package:stale_flutter_app/settings.dart';
import 'package:stale_flutter_app/theme.dart';

void main() {
  test('themeLabel returns the enum name', () {
    expect(themeLabel(AppTheme.light), 'light');
    expect(themeLabel(AppTheme.dark), 'dark');
  });

  test('buildTheme uses Material 3 and the migrated tab indicator color', () {
    final theme = buildTheme();
    expect(theme.useMaterial3, isTrue);
    expect(theme.tabBarTheme.indicatorColor, Colors.blue);
  });

  testWidgets('SettingsActions renders a Save button', (tester) async {
    await tester.pumpWidget(
      const MaterialApp(home: Scaffold(body: SettingsActions())),
    );
    expect(find.text('Save'), findsOneWidget);
    expect(find.byType(TextButton), findsOneWidget);
  });
}
