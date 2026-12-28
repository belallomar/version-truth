import 'package:flutter/material.dart';

class SettingsActions extends StatelessWidget {
  const SettingsActions({super.key});

  @override
  Widget build(BuildContext context) {
    return ButtonBar(
      children: [
        TextButton(
          onPressed: () {},
          child: const Text('Save', textScaleFactor: 1.0),
        ),
      ],
    );
  }
}
