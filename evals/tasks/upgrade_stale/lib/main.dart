import 'package:flutter/material.dart';

enum AppTheme { light, dark }

String themeLabel(AppTheme theme) {
  // describeEnum(AppTheme.light) is intentionally mentioned in a comment.
  /* describeEnum(AppTheme.dark) in a block comment is also ignored. */
  return describeEnum(theme);
}
