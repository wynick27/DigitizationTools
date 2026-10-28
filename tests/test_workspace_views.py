import unittest

from PyQt6.QtCore import QCoreApplication

from tools.workspace_views import (
    IMAGE_EDITING,
    IMAGE_LOCATION,
    IMAGE_NAVIGATION,
    ImageEditExtension,
    ImageEditExtensionFactory,
    ImageCoordinateMapper,
    WorkspaceViewManager,
    WorkspaceViewSpec,
)


class FakeScene:
    def removeItem(self, _item):
        pass


class FakeCanvas:
    def __init__(self):
        self.scene = FakeScene()


class CountingFactory(ImageEditExtensionFactory):
    def __init__(self):
        self.created = 0

    def create(self, canvas, owner_key, parent=None):
        self.created += 1
        return ImageEditExtension(canvas, owner_key, parent)


class WorkspaceViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def test_read_only_views_do_not_create_image_editing_state(self):
        factory = CountingFactory()
        manager = WorkspaceViewManager(FakeCanvas(), factory)
        events = []
        manager.register(WorkspaceViewSpec(
            "normal", "普通", lambda: events.append("normal+") or True,
            lambda: events.append("normal-") or True,
            frozenset((IMAGE_NAVIGATION, IMAGE_LOCATION)),
        ))
        manager.register(WorkspaceViewSpec(
            "headword", "词头", lambda: events.append("headword+") or True,
            lambda: events.append("headword-") or True,
            frozenset((IMAGE_NAVIGATION, IMAGE_LOCATION)),
        ))
        self.assertTrue(manager.activate("normal"))
        self.assertTrue(manager.activate("headword"))
        self.assertEqual(factory.created, 0)
        self.assertIsNone(manager.image_edit_extension)

    def test_coordinate_mapping_round_trips_supported_formats(self):
        for coordinate_type, bbox in (
            ("normalized", [0.1, 0.2, 0.8, 0.9]),
            ("mineru_page_1000", [100, 200, 800, 900]),
            ("absolute", [120, 240, 960, 1080]),
        ):
            with self.subTest(coordinate_type=coordinate_type):
                pixels = ImageCoordinateMapper.to_pixels(
                    bbox, coordinate_type, 1200, 1600
                )
                restored = ImageCoordinateMapper.from_pixels(
                    pixels, coordinate_type, 1200, 1600
                )
                for actual, expected in zip(restored, bbox):
                    self.assertAlmostEqual(actual, expected)
    def test_edit_extension_is_lazy_and_released_on_leave(self):
        factory = CountingFactory()
        manager = WorkspaceViewManager(FakeCanvas(), factory)
        manager.register(WorkspaceViewSpec(
            "normal", "普通", lambda: True, lambda: True,
            frozenset((IMAGE_NAVIGATION,)),
        ))
        manager.register(WorkspaceViewSpec(
            "image_revision", "图片修订", lambda: True, lambda: True,
            frozenset((IMAGE_NAVIGATION, IMAGE_EDITING)),
        ))
        manager.activate("normal")
        manager.activate("image_revision")
        self.assertEqual(factory.created, 1)
        self.assertIsNotNone(manager.image_edit_extension)
        manager.activate("normal")
        self.assertIsNone(manager.image_edit_extension)

    def test_failed_deactivation_keeps_current_view(self):
        manager = WorkspaceViewManager(FakeCanvas())
        manager.register(WorkspaceViewSpec(
            "normal", "普通", lambda: True, lambda: False,
            frozenset(),
        ))
        manager.register(WorkspaceViewSpec(
            "other", "其他", lambda: True, lambda: True,
            frozenset(),
        ))
        manager.activate("normal")
        self.assertFalse(manager.activate("other"))
        self.assertEqual(manager.current_key, "normal")


if __name__ == "__main__":
    unittest.main()
