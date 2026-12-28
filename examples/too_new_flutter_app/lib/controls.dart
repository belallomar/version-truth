import 'package:flutter/material.dart';

Widget groupedRadios() {
  return RadioGroup<int>(
    groupValue: 1,
    onChanged: (_) {},
    child: const Radio<int>(value: 1),
  );
}
