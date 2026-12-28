import 'package:flutter/material.dart';

ThemeData buildTheme() {
  return ThemeData(
    useMaterial3: true,
    dialogBackgroundColor: Colors.white,
    indicatorColor: Colors.blue,
    tabBarTheme: const TabBarThemeData(indicatorColor: Colors.blue),
  );
}
